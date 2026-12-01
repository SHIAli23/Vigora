"""Sources and image conversion for the photo origin dataset (build_dataset.py --task origin).

Builds the "real" and "ai" classes of origin_classes.py from open datasets
(no photos of our own are needed; any in ml/extra_origin/<class>/ are added):

    real  julienlucas/midjourney-dalle-sd-nanobananapro-dataset, label "real"
          HPAI-BSC/SuSy-Dataset, the COCO photos
    ai    julienlucas/midjourney-dalle-sd-nanobananapro-dataset, label "fake"
          HPAI-BSC/SuSy-Dataset, the DALL-E 3 and DiffusionDB images

"internet" has no source yet, so it gets no images and no folder.

How each source is read (checked against the real data):
  * julienlucas: 11 parquet files (data/train-*, data/test-*) with the columns
    image {bytes, path} and label (0 = fake, 1 = real). The rows are stored in
    long runs of the same label and generator, so whole row groups (~240 rows,
    ~100 MB) are read in a random order and only ROWS_PER_GROUP rows are taken
    from each before moving on, which mixes the generators. The two test files
    hold the same images; the duplicate check drops the copies.
  * SuSy: three zip archives (data/train.zip 15 GB, val.zip, test.zip) with
    <split>/<source>/<file> inside (coco: JPEG ~640 px, dalle-3-images: JPEG up
    to 1280 px, diffusiondb: PNG 512-1024 px) plus one parquet copy per folder,
    which is skipped. Only the zip directory and the chosen files are read
    (HTTP range requests), never a whole archive. The dataset card has no
    license field; the license of each part is the one its card lists.

Why every image is converted the same way: the sources differ in file format
(PNG vs JPEG), size and metadata, and a model learns such differences far more
easily than the real traces of a camera or a generator ("PNG = AI", "big =
real"). So every image of every class becomes an RGB JPEG (colors converted to
sRGB, no EXIF / ICC / comments), the longer side shrunk to at most MAX_SIDE
(never enlarged), saved with a JPEG quality drawn at random between
QUALITY_MIN and QUALITY_MAX (fixed per image by the seed).
"""

from __future__ import annotations

import io
import random
import struct
import zlib
import zipfile
from collections import Counter
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image, ImageCms, ImageOps

from build_dataset import (
    DOWNLOAD_BATCH,
    OWN,
    TEST_FRACTION,
    Item,
    Source,
    UniquePool,
    difference_hash,
    hf_link,
    read_license,
    safe_name,
    short_id,
)

MAX_SIDE = 1024
QUALITY_MIN, QUALITY_MAX = 80, 95
DEFAULT_PER_CLASS = 1500
ROWS_PER_GROUP = 120

JULIEN_REPO = "julienlucas/midjourney-dalle-sd-nanobananapro-dataset"
SUSY_REPO = "HPAI-BSC/SuSy-Dataset"
SUSY_ZIPS = ("train", "val", "test")
JULIEN_LABELS = {"fake": 0, "real": 1}

# The classes this dataset fills ("internet" has no source yet).
BUILT_CLASSES = ("real", "ai")

# source key -> (class, where it comes from)
SOURCES = {
    "julienlucas_real": ("real", ("julien", "real")),
    "susy_coco": ("real", ("susy", "coco")),
    "julienlucas_fake": ("ai", ("julien", "fake")),
    "susy_dalle3": ("ai", ("susy", "dalle-3-images")),
    "susy_diffusiondb": ("ai", ("susy", "diffusiondb")),
}
DEFAULT_HOLDOUT = "susy_dalle3"

# The SuSy card has no license field; these are the licenses it lists per part.
SUSY_LICENSES = {
    "coco": ("cc-by-4.0", "COCO photos come from Flickr; CC BY 4.0 as listed in the SuSy dataset card"),
    "dalle-3-images": ("mit", "from ehristoforu/dalle-3-images, MIT as listed in the SuSy dataset card"),
    "diffusiondb": ("cc0-1.0", "from DiffusionDB, CC0 1.0 as listed in the SuSy dataset card"),
}

_SRGB = None


# ---------------------------------------------------------------- images


def jpeg_quality(seed: int, source: str, name: str) -> int:
    """JPEG quality for one image: random in [QUALITY_MIN, QUALITY_MAX], the same on every run."""
    return random.Random(f"{seed}:quality:{source}:{name}").randint(QUALITY_MIN, QUALITY_MAX)


def _to_srgb_rgb(img: Image.Image) -> Image.Image:
    """RGB in sRGB colors: transparency on white, an embedded color profile applied."""
    global _SRGB
    if img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        flat = Image.new("RGB", rgba.size, (255, 255, 255))
        flat.paste(rgba, mask=rgba.getchannel("A"))
        return flat
    icc = img.info.get("icc_profile")
    if icc:
        try:
            if _SRGB is None:
                _SRGB = ImageCms.createProfile("sRGB")
            src = ImageCms.ImageCmsProfile(io.BytesIO(icc))
            return ImageCms.profileToProfile(img, src, _SRGB, outputMode="RGB")
        except Exception:  # noqa: BLE001 - a broken profile: use the pixels as they are
            pass
    return img.convert("RGB")


def to_origin_jpeg(img: Image.Image, quality: int) -> tuple[bytes, int]:
    """Equalise one image: RGB sRGB JPEG, longer side <= MAX_SIDE, no metadata. Returns (jpeg, hash)."""
    img = _to_srgb_rgb(ImageOps.exif_transpose(img))
    img.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.LANCZOS)  # only ever shrinks
    clean = Image.new("RGB", img.size)  # a fresh image carries no EXIF, ICC, comment or DPI
    clean.paste(img)
    buf = io.BytesIO()
    clean.save(buf, "JPEG", quality=quality)
    return buf.getvalue(), difference_hash(clean)


def make_origin_item(image: Image.Image | bytes | Path | str, label: str, source: str, name: str, seed: int) -> Item:
    if isinstance(image, bytes):
        image = io.BytesIO(image)
    if not isinstance(image, Image.Image):
        image = Image.open(image)
    with image:
        image.load()
        jpeg, h = to_origin_jpeg(image, jpeg_quality(seed, source, name))
    return Item(label=label, source=source, name=name, jpeg=jpeg, hash=h)


# ---------------------------------------------------------------- sources


def make_sources(own_folder: str) -> dict[str, Source]:
    sources = {OWN: Source(OWN, f"Our own photos ({own_folder})", f"{own_folder}/<class>/", license="own photos")}
    for key, (label, (repo, part)) in SOURCES.items():
        if repo == "julien":
            note = "the dataset card does not say where the real photos come from" if part == "real" else ""
            sources[key] = Source(key, f"{JULIEN_REPO} ({part})", hf_link(JULIEN_REPO), note=note)
        else:
            lic, note = SUSY_LICENSES[part]
            sources[key] = Source(key, f"{SUSY_REPO} ({part})", hf_link(SUSY_REPO), note=note, license=lic)
    return sources


def iter_julienlucas(part: str, seed: int) -> Iterator[Item]:
    """Rows of one label from the julienlucas parquet files, row groups in a random order."""
    import pyarrow.parquet as pq
    from huggingface_hub import HfFileSystem

    fs = HfFileSystem()
    want = JULIEN_LABELS[part]
    files = sorted(p for p in fs.ls(f"datasets/{JULIEN_REPO}/data", detail=False) if p.endswith(".parquet"))
    groups = []  # (file, row group) that hold rows with this label
    for path in files:
        meta = pq.ParquetFile(fs.open(path, "rb")).metadata
        # The image struct takes two leaf columns (bytes, path), so look "label" up by name.
        col = next(i for i in range(meta.num_columns) if meta.schema.column(i).path == "label")
        for g in range(meta.num_row_groups):
            stats = meta.row_group(g).column(col).statistics
            if stats is None or not stats.has_min_max or stats.min <= want <= stats.max:
                groups.append((path, g))
    print(f"  {part}: {len(groups)} row groups in {len(files)} parquet files hold label {want} ({part})")
    rng = random.Random(f"{seed}:julienlucas:{part}")
    rng.shuffle(groups)

    key = f"julienlucas_{part}"
    label = SOURCES[key][0]

    def read_group(path: str, g: int):
        return pq.ParquetFile(fs.open(path, "rb")).read_row_group(g, columns=["image", "label"])

    def items(path: str, g: int, table, rows: list[int]) -> Iterator[Item]:
        for i in rows:
            name = f"{key}_{short_id(f'{path}:{g}:{i}')}"
            try:
                yield make_origin_item(table.column("image")[i].as_py()["bytes"], label, key, name, seed)
            except Exception as exc:  # noqa: BLE001
                print(f"  WARNING: skipped {path} row group {g} row {i}: {exc}")

    # First pass: up to ROWS_PER_GROUP rows of each group, so many generators are mixed.
    leftovers: list[tuple[str, int, list[int]]] = []
    for path, g in groups:
        table = read_group(path, g)
        rows = [i for i, v in enumerate(table.column("label").to_pylist()) if v == want]
        rng.shuffle(rows)
        if rows[ROWS_PER_GROUP:]:
            leftovers.append((path, g, rows[ROWS_PER_GROUP:]))
        yield from items(path, g, table, rows[:ROWS_PER_GROUP])
    # Second pass, only reached if the first was not enough: the rest of each group (read again).
    for path, g, rows in leftovers:
        yield from items(path, g, read_group(path, g), rows)


def read_zip_member(read_range: Callable[[int, int], bytes], info: zipfile.ZipInfo) -> bytes:
    """One file from a zip archive, reading only its bytes (read_range(start, end) -> bytes)."""
    header = read_range(info.header_offset, info.header_offset + 30)
    if header[:4] != b"PK\x03\x04":
        raise ValueError(f"no local zip header for {info.filename}")
    name_len, extra_len = struct.unpack("<HH", header[26:30])
    start = info.header_offset + 30 + name_len + extra_len
    raw = read_range(start, start + info.compress_size)
    if info.compress_type == zipfile.ZIP_STORED:
        data = raw
    elif info.compress_type == zipfile.ZIP_DEFLATED:
        data = zlib.decompress(raw, -15)
    else:
        raise ValueError(f"unsupported zip compression {info.compress_type} for {info.filename}")
    if zlib.crc32(data) != info.CRC:
        raise ValueError(f"CRC mismatch for {info.filename}")
    return data


def iter_susy(part: str, key: str, seed: int) -> Iterator[Item]:
    """Images of one SuSy part (all three zips together) in a random order."""
    from huggingface_hub import HfFileSystem

    fs = HfFileSystem()
    members: list[tuple[str, zipfile.ZipInfo]] = []
    for split in SUSY_ZIPS:
        path = f"datasets/{SUSY_REPO}/data/{split}.zip"
        with fs.open(path, "rb", block_size=1 << 20) as f:
            infos = zipfile.ZipFile(f).infolist()
        found = [
            i for i in infos
            if i.filename.startswith(f"{split}/{part}/") and not i.is_dir() and not i.filename.endswith(".parquet")
        ]
        members += [(path, i) for i in found]
        print(f"  {part}: {len(found)} images in {split}.zip")
    members.sort(key=lambda m: m[1].filename)
    random.Random(f"{seed}:susy:{part}").shuffle(members)
    label = SOURCES[key][0]

    def fetch(member: tuple[str, zipfile.ZipInfo]) -> Item | None:
        path, info = member
        try:
            data = read_zip_member(lambda a, b: fs.cat_file(path, start=a, end=b), info)
            name = f"{key}_{safe_name(Path(info.filename).stem)}_{short_id(info.filename)}"
            return make_origin_item(data, label, key, name, seed)
        except Exception as exc:  # noqa: BLE001
            print(f"  WARNING: skipped {info.filename}: {exc}")
            return None

    with ThreadPoolExecutor(max_workers=8) as pool:
        for start in range(0, len(members), DOWNLOAD_BATCH):
            for it in pool.map(fetch, members[start : start + DOWNLOAD_BATCH]):
                if it is not None:
                    yield it


def open_stream(key: str, seed: int) -> Iterator[Item]:
    """The images of one source, converted, in a random (seeded) order."""
    repo, part = SOURCES[key][1]
    return iter_julienlucas(part, seed) if repo == "julien" else iter_susy(part, key, seed)


# ---------------------------------------------------------------- mixing


def take_evenly(pool: UniquePool, streams: dict[str, Iterator[Item]], need: int, on_error=None) -> Counter:
    """Add `need` unique images, one from each stream in turn, so the sources are mixed as evenly as possible.

    A stream that runs out (or fails) drops out and the others fill its share.
    Returns how many images each stream gave.
    """
    got: Counter = Counter()
    active = dict(streams)
    while sum(got.values()) < need and active:
        for key in list(active):
            if sum(got.values()) >= need:
                break
            try:
                while True:  # skip duplicates until one image is taken from this stream
                    if pool.add(next(active[key])):
                        got[key] += 1
                        break
            except StopIteration:
                del active[key]
            except Exception as exc:  # noqa: BLE001 - keep going with the other sources
                del active[key]
                if on_error is None:
                    raise
                on_error(key, exc)
    return got


def collect(args, sources: dict[str, Source], own_items: list[Item]) -> UniquePool:
    """Own photos first, then per class an even mix of its sources, then the held-out source for test."""
    pool = UniquePool()
    for it in own_items:
        pool.add(it)
    own_counts = Counter(i.label for i in pool.items)
    print("  " + ", ".join(f"{c}: {own_counts[c]}" for c in BUILT_CLASSES))
    sources[OWN].status = "ok"

    def failed(key: str, exc: Exception) -> None:
        sources[key].status = f"failed: {type(exc).__name__}: {exc}"
        print(f"  WARNING: could not load {sources[key].name}, continuing without it.\n  {sources[key].status}")

    def start(key: str) -> Iterator[Item] | None:
        source = sources[key]
        print(f"\n{source.name}:")
        if key.startswith("julienlucas"):
            source.license = read_license(JULIEN_REPO)  # from its dataset card (SuSy parts are set in make_sources)
        try:
            stream = open_stream(key, args.seed)
        except Exception as exc:  # noqa: BLE001
            failed(key, exc)
            return None
        source.status = "ok"
        return stream

    holdout = args.holdout_source
    for label in BUILT_CLASSES:
        need = max(0, args.per_class - own_counts[label])
        keys = [k for k, (c, _) in SOURCES.items() if c == label and k != holdout]
        streams = {k: s for k in keys if (s := start(k)) is not None}
        print(f"\n{label}: mixing {need} images from {', '.join(streams) or 'no source'} ...")
        got = take_evenly(pool, streams, need, on_error=failed)
        print(f"  {label}: " + ", ".join(f"{k} {got[k]}" for k in keys) + f" (needed {need})")

    if holdout:
        label = SOURCES[holdout][0]
        need = round(args.per_class * TEST_FRACTION)  # as many as the test share of a class
        stream = start(holdout)
        if stream is not None:
            got = take_evenly(pool, {holdout: stream}, need, on_error=failed)
            print(f"  held out for test only: {got[holdout]} of {need} ({label})")
    for key in SOURCES:
        if sources[key].status == "not used":
            sources[key].status = "not needed"
    return pool
