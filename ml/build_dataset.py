"""Build a balanced image dataset for the photo classifier.

Collects photos for the classes in classes.py from public Hugging Face datasets
and from our own photos in ml/extra/<class>/, cleans them up and saves an image
folder that train.py can read:

    ml/data/{train,val,test}/{fire,accident,normal}/*.jpg
    ml/data/stats.json     images per class/split and per source
    ml/data/sources.json   where the images came from, with licenses

Steps: our own photos first, then each source in random order (fixed seed).
Every image is converted to RGB JPEG (longer side <= 512 px) and dropped if it
is an exact or near duplicate (difference hash) of one already taken. A source
keeps giving images until its class has enough unique ones or it runs out, so
classes stay balanced even though the public sets contain many augmented copies
and video frames of the same scene. Then each class is split 80/10/10 (half of
our own photos go to test, the rest to train) and the files are written.

How each source is read (checked against the real data):
  * Vertex-Test/FireSmokeDataset is a YOLO detection set: Data/<split>/images
    with one label file per image in Data/<split>/labels (classes from
    data.yaml: 0 = fire, 1 = smoke). The `datasets` loader drops the file names,
    so labels can't be matched to images there; instead the file list is read
    with huggingface_hub and an image counts as "fire" when its label file is
    not empty. Only the images that are used get downloaded.
  * hiennguyen9874/traffic-accident-detection loads with `datasets`; the
    boolean column is_accident gives "accident" (True) or "normal" (False).
    Up to half of "normal" comes from here (roads without an accident, so the
    model does not learn "road = accident"); Imagenette fills the rest.
  * frgfm/imagenette only has a loading script, which `datasets` no longer
    runs. Its own file lists (metadata/imagenette2-320/*.txt) are used to sample
    images, which are read from the archive the script points to, downloaded
    with datasets.DownloadManager.

With --task origin the dataset of the second model (real / ai, see
origin_classes.py) is built from open datasets into ml/data_origin instead;
the sources and the conversion that gives every class the same file format
are in origin_dataset.py. --holdout-source puts one source only in the test
split (default: the DALL-E 3 images) to show how the model does on a
generator it has never seen.

Usage:
    python ml/build_dataset.py [--task incident | origin] [--per-class 1200 (1500 for origin)]
                               [--seed 42] [--out ml/data] [--skip-download]
                               [--holdout-source susy_dalle3 | none]  (origin only)
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import random
import re
import shutil
import sys
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageOps

from classes import CLASSES
from tasks import add_task_argument, task_settings

ML_DIR = Path(__file__).resolve().parent
EXTRA_DIR = ML_DIR / "extra"  # set by use_task()

SPLITS = ("train", "val", "test")
VAL_FRACTION = 0.1
TEST_FRACTION = 0.1
MAX_SIDE = 512
JPEG_QUALITY = 90
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png"}

# Two images whose 64-bit difference hashes differ in at most this many bits
# are treated as the same photo (checked by eye: at 5 bits the pairs are still
# the same photo with noise, a small crop or the next video frame).
NEAR_DUPLICATE_BITS = 5
# Imagenette is read from one archive in a single pass, so it can't be topped up
# later; read this many times the number of images needed.
IMAGENETTE_MARGIN = 1.5
DOWNLOAD_BATCH = 32

OWN = "own"

FIRESMOKE_REPO = "Vertex-Test/FireSmokeDataset"
TRAFFIC_REPO = "hiennguyen9874/traffic-accident-detection"
IMAGENETTE_REPO = "frgfm/imagenette"
IMAGENETTE_ARCHIVE = "https://s3.amazonaws.com/fast-ai-imageclas/imagenette2-320.tgz"


@dataclass
class Item:
    """One image ready to be written: already converted to JPEG."""

    label: str
    source: str
    name: str
    jpeg: bytes
    hash: int


@dataclass
class Source:
    key: str
    name: str
    link: str
    note: str = ""
    license: str | None = None
    status: str = "not used"
    used: Counter = field(default_factory=Counter)


def hf_link(repo: str) -> str:
    return f"https://huggingface.co/datasets/{repo}"


def use_task(task: str) -> None:
    """Point the class list and the own-photos folder of this module at the task."""
    global CLASSES, EXTRA_DIR
    settings = task_settings(task)
    CLASSES, EXTRA_DIR = settings.classes.CLASSES, settings.extra_dir


def own_folder() -> str:
    """The own-photos folder as shown in sources.json (relative to the repo when inside it)."""
    return EXTRA_DIR.relative_to(ML_DIR.parent).as_posix() if EXTRA_DIR.is_relative_to(ML_DIR.parent) else str(EXTRA_DIR)


def make_sources() -> dict[str, Source]:
    own = own_folder()
    return {
        OWN: Source(OWN, f"Our own photos ({own})", f"{own}/<class>/", license="own photos"),
        "firesmoke": Source("firesmoke", FIRESMOKE_REPO, hf_link(FIRESMOKE_REPO)),
        "traffic": Source("traffic", TRAFFIC_REPO, hf_link(TRAFFIC_REPO)),
        "imagenette": Source(
            "imagenette",
            IMAGENETTE_REPO,
            hf_link(IMAGENETTE_REPO),
            note=(
                "Images are a subset of ImageNet, whose terms of access allow "
                "non-commercial research and educational use only."
            ),
        ),
    }


# ---------------------------------------------------------------- images


def difference_hash(img: Image.Image, size: int = 8) -> int:
    """64-bit perceptual hash: compares neighbouring pixels of a 9x8 thumbnail."""
    small = img.convert("L").resize((size + 1, size), Image.Resampling.LANCZOS)
    px = small.tobytes()
    bits = 0
    for y in range(size):
        row = y * (size + 1)
        for x in range(size):
            bits = (bits << 1) | (px[row + x] > px[row + x + 1])
    return bits


def to_jpeg(img: Image.Image) -> tuple[bytes, int]:
    """Convert to RGB, shrink so the longer side is <= MAX_SIDE, encode as JPEG."""
    img = ImageOps.exif_transpose(img)
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        img = Image.new("RGB", rgba.size, (255, 255, 255))
        img.paste(rgba, mask=rgba.getchannel("A"))
    else:
        img = img.convert("RGB")
    img.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=JPEG_QUALITY, optimize=True)
    return buf.getvalue(), difference_hash(img)


def make_item(image: Image.Image | bytes | Path | str, label: str, source: str, name: str) -> Item:
    if isinstance(image, bytes):
        image = io.BytesIO(image)
    if not isinstance(image, Image.Image):
        image = Image.open(image)
    with image:
        image.load()
        jpeg, h = to_jpeg(image)
    return Item(label=label, source=source, name=name, jpeg=jpeg, hash=h)


def safe_name(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", text).strip("_")[:60] or "img"


def short_id(text: str) -> str:
    return hashlib.sha1(text.encode()).hexdigest()[:12]


# --------------------------------------------------------- dedup and split


class UniquePool:
    """Collects images, refusing exact and near duplicates of earlier ones.

    Whatever is added first wins, so our own photos (added first) are never
    dropped in favour of a downloaded copy.
    """

    def __init__(self, max_bits: int = NEAR_DUPLICATE_BITS):
        self.max_bits = max_bits
        self.items: list[Item] = []
        self.removed: Counter = Counter()
        self._digests: set[str] = set()

    def add(self, item: Item) -> bool:
        digest = hashlib.sha256(item.jpeg).hexdigest()
        if digest in self._digests:
            self.removed["exact"] += 1
            return False
        if any((item.hash ^ kept.hash).bit_count() <= self.max_bits for kept in self.items):
            self.removed["near"] += 1
            return False
        self._digests.add(digest)
        self.items.append(item)
        return True

    def take(self, candidates: Iterable[Item], need: int) -> int:
        """Add candidates until `need` of them were unique; return how many were."""
        got = 0
        if need <= 0:
            return 0
        for item in candidates:
            if self.add(item):
                got += 1
                if got >= need:
                    break
        return got


def dedupe(items: Iterable[Item], max_bits: int = NEAR_DUPLICATE_BITS) -> tuple[list[Item], Counter]:
    """Keep the first of every group of identical or near-identical images."""
    pool = UniquePool(max_bits)
    for item in items:
        pool.add(item)
    return pool.items, pool.removed


def split_items(
    items: list[Item], seed: int, holdout: str | None = None, classes: Iterable[str] | None = None
) -> dict[str, list[Item]]:
    """Stratified 80/10/10 split per class; own photos: half to test, rest to train.

    Every image of the `holdout` source goes to test only.
    """
    splits: dict[str, list[Item]] = {s: [] for s in SPLITS}
    for label in classes or CLASSES:
        rng = random.Random(f"{seed}:split:{label}")
        pool = sorted((i for i in items if i.label == label), key=lambda i: (i.source, i.name))
        splits["test"] += [i for i in pool if holdout and i.source == holdout]
        pool = [i for i in pool if not (holdout and i.source == holdout)]
        own = [i for i in pool if i.source == OWN]
        rest = [i for i in pool if i.source != OWN]
        rng.shuffle(own)
        rng.shuffle(rest)

        n_own_test = (len(own) + 1) // 2
        splits["test"] += own[:n_own_test]
        splits["train"] += own[n_own_test:]

        n_test = round(len(rest) * TEST_FRACTION)
        n_val = round(len(rest) * VAL_FRACTION)
        splits["test"] += rest[:n_test]
        splits["val"] += rest[n_test : n_test + n_val]
        splits["train"] += rest[n_test + n_val :]
    return splits


# ----------------------------------------------------------------- sources
# Each source yields converted images in a random (seeded) order, lazily, so
# only as many are downloaded and converted as are actually needed.


def load_own_photos(extra_dir: Path, classes: Iterable[str] | None = None, convert=None) -> list[Item]:
    """Our own photos from extra_dir/<class>/, converted with convert(path, label, source, name)."""
    convert = convert or make_item
    items = []
    for label in classes or CLASSES:
        folder = extra_dir / label
        if not folder.is_dir():
            continue
        for path in sorted(folder.iterdir()):
            if path.suffix.lower() not in IMAGE_SUFFIXES:
                continue
            try:
                items.append(convert(path, label, OWN, f"{safe_name(path.stem)}_{short_id(path.name)}"))
            except Exception as exc:  # noqa: BLE001 - a broken photo should not stop the build
                print(f"  WARNING: skipped {path}: {exc}")
    return items


def iter_firesmoke(seed: int) -> Iterator[Item]:
    from concurrent.futures import ThreadPoolExecutor

    from huggingface_hub import HfApi, hf_hub_download

    yaml_path = hf_hub_download(FIRESMOKE_REPO, "Data/data.yaml", repo_type="dataset")
    names = re.search(r"names:\s*(\[.*\])", Path(yaml_path).read_text(encoding="utf-8"))
    print(f"  data.yaml classes: {names.group(1) if names else 'unknown'} (YOLO label files, any box -> fire)")

    sizes = {
        f.path: f.size
        for f in HfApi().list_repo_tree(FIRESMOKE_REPO, path_in_repo="Data", recursive=True, repo_type="dataset")
        if getattr(f, "size", None) is not None
    }
    positives, empty = [], 0
    for path, size in sizes.items():
        if "/labels/" not in path or not path.endswith(".txt"):
            continue
        image = path.replace("/labels/", "/images/")[: -len(".txt")] + ".jpg"
        if image not in sizes:
            continue
        if size > 0:
            positives.append(image)
        else:
            empty += 1
    print(f"  {len(positives)} images with fire/smoke boxes, {empty} without boxes (skipped)")
    for p in sorted(positives)[:3]:
        print(f"    e.g. {p}")

    order = sorted(positives)
    random.Random(f"{seed}:firesmoke").shuffle(order)

    def fetch(path: str) -> Item | None:
        try:
            local = hf_hub_download(FIRESMOKE_REPO, path, repo_type="dataset")
            return make_item(Path(local), "fire", "firesmoke", f"firesmoke_{short_id(path)}")
        except Exception as exc:  # noqa: BLE001
            print(f"  WARNING: skipped {path}: {exc}")
            return None

    print("  downloading in batches ...")
    with ThreadPoolExecutor(max_workers=8) as pool:
        for start in range(0, len(order), DOWNLOAD_BATCH):
            for item in pool.map(fetch, order[start : start + DOWNLOAD_BATCH]):
                if item is not None:
                    yield item


def open_traffic(seed: int) -> dict[str, Iterator[Item]]:
    from datasets import load_dataset

    ds = load_dataset(TRAFFIC_REPO, split="train")
    print(f"  features: {list(ds.features)} ({len(ds)} rows)")
    for row in ds.select(range(min(3, len(ds)))):
        print(f"    e.g. image_id={row['image_id']} is_accident={row['is_accident']} size={row['image'].size}")

    flags = list(ds["is_accident"])
    by_label = {
        "accident": [i for i, f in enumerate(flags) if f],
        "normal": [i for i, f in enumerate(flags) if not f],
    }
    print(f"  is_accident: {len(by_label['accident'])} true -> accident, {len(by_label['normal'])} false -> normal")

    def rows(label: str, indices: list[int]) -> Iterator[Item]:
        random.Random(f"{seed}:traffic:{label}").shuffle(indices)
        for idx in indices:
            row = ds[idx]
            try:
                yield make_item(row["image"], label, "traffic", f"traffic_{row['image_id']}")
            except Exception as exc:  # noqa: BLE001
                print(f"  WARNING: skipped row {idx}: {exc}")

    return {label: rows(label, indices) for label, indices in by_label.items()}


def iter_imagenette(need: int, seed: int) -> Iterator[Item]:
    import datasets
    from huggingface_hub import hf_hub_download

    listed: list[str] = []
    for part in ("train", "val"):
        txt = hf_hub_download(IMAGENETTE_REPO, f"metadata/imagenette2-320/{part}.txt", repo_type="dataset")
        listed += [line.strip() for line in Path(txt).read_text(encoding="utf-8").splitlines() if line.strip()]
    folders = Counter(p.split("/")[2] for p in listed)
    print(f"  {len(listed)} images in {len(folders)} ImageNet classes (320px version)")

    rng = random.Random(f"{seed}:imagenette")
    chosen = set(rng.sample(sorted(listed), min(math.ceil(need * IMAGENETTE_MARGIN), len(listed))))
    print(f"  reading {len(chosen)} images from {IMAGENETTE_ARCHIVE} ...")

    dl = datasets.DownloadManager(dataset_name="imagenette")
    archive = dl.download(IMAGENETTE_ARCHIVE)
    items = []
    for path, file in dl.iter_archive(archive):
        path = path.replace("\\", "/").removeprefix("./")
        if path not in chosen:
            continue
        try:
            items.append(make_item(file.read(), "normal", "imagenette", f"imagenette_{safe_name(Path(path).stem)}"))
        except Exception as exc:  # noqa: BLE001
            print(f"  WARNING: skipped {path}: {exc}")
    if len(items) < len(chosen):
        print(f"  WARNING: found only {len(items)} of {len(chosen)} listed images in the archive")
    # The archive is sorted by class; shuffle so stopping early keeps the variety.
    items.sort(key=lambda i: i.name)
    rng.shuffle(items)
    yield from items


def read_license(repo: str) -> str | None:
    from huggingface_hub import HfApi

    try:
        card = HfApi().dataset_info(repo).card_data
        value = card.to_dict().get("license") if card else None
    except Exception:  # noqa: BLE001
        return None
    if isinstance(value, list):
        value = ", ".join(value)
    return value or None


def license_warning(source: Source) -> str | None:
    if source.key == OWN:
        return None
    lic = (source.license or "").lower()
    if not lic or lic in {"other", "unknown"}:
        return f"license of {source.name} is unknown - check before any public or commercial use"
    if re.search(r"(^|[-_ ])nc([-_ ]|$)|non-?commercial", f"{lic} {source.note.lower()}"):
        return f"{source.name} allows non-commercial use only ({source.license}; {source.note})".rstrip("; ")
    return None


def collect(args: argparse.Namespace, sources: dict[str, Source]) -> UniquePool:
    pool = UniquePool()
    print(f"Own photos from {EXTRA_DIR}:")
    own = load_own_photos(EXTRA_DIR)
    for item in own:
        pool.add(item)
    own_counts = Counter(i.label for i in pool.items)
    print("  " + ", ".join(f"{c}: {own_counts[c]}" for c in CLASSES))
    sources[OWN].status = "ok"

    if args.skip_download:
        for key in ("firesmoke", "traffic", "imagenette"):
            sources[key].status = "skipped (--skip-download)"
        return pool

    room = {c: max(0, args.per_class - own_counts[c]) for c in CLASSES}

    def start(key: str) -> Source:
        source = sources[key]
        print(f"\n{source.name}:")
        source.license = read_license(source.name)
        return source

    def fill(source: Source, label: str, candidates, need: int) -> int:
        """Take up to `need` unique images; a failing source is reported, not fatal."""
        before = sum(pool.removed.values())
        try:
            got = pool.take(candidates, need)
        except Exception as exc:  # noqa: BLE001 - keep going with the other sources
            got = sum(1 for i in pool.items if i.source == source.key and i.label == label)
            source.status = f"failed: {type(exc).__name__}: {exc}"
            print(f"  WARNING: could not load {source.name} ({label}), continuing without it.\n  {source.status}")
            return got
        if not source.status.startswith("failed"):
            source.status = "ok"
        dups = sum(pool.removed.values()) - before
        note = "" if got >= need else "  <- source ran out"
        print(f"  {label}: {got} of {need} needed ({dups} duplicates skipped){note}")
        return got

    def failed(source: Source, exc: Exception) -> None:
        source.status = f"failed: {type(exc).__name__}: {exc}"
        print(f"  WARNING: could not load {source.name}, continuing without it.\n  {source.status}")

    if room["fire"]:
        source = start("firesmoke")
        try:
            fill(source, "fire", iter_firesmoke(args.seed), room["fire"])
        except Exception as exc:  # noqa: BLE001
            failed(source, exc)

    traffic_normal = 0
    want_traffic_normal = room["normal"] // 2
    if room["accident"] or want_traffic_normal:
        source = start("traffic")
        try:
            streams = open_traffic(args.seed)
        except Exception as exc:  # noqa: BLE001
            failed(source, exc)
        else:
            fill(source, "accident", streams["accident"], room["accident"])
            traffic_normal = fill(source, "normal", streams["normal"], want_traffic_normal)

    want_imagenette = room["normal"] - traffic_normal
    if want_imagenette:
        source = start("imagenette")
        try:
            fill(source, "normal", iter_imagenette(want_imagenette, args.seed), want_imagenette)
        except Exception as exc:  # noqa: BLE001
            failed(source, exc)
    return pool


# ------------------------------------------------------------------ output


def write_dataset(out: Path, splits: dict[str, list[Item]], classes: Iterable[str] | None = None) -> None:
    for split in SPLITS:
        shutil.rmtree(out / split, ignore_errors=True)
    for split, items in splits.items():
        used: set[Path] = set()
        for item in items:
            folder = out / split / item.label
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / f"{item.name}.jpg"
            n = 2
            while path in used:
                path = folder / f"{item.name}_{n}.jpg"
                n += 1
            used.add(path)
            path.write_bytes(item.jpeg)
    for split in SPLITS:
        for label in classes or CLASSES:
            (out / split / label).mkdir(parents=True, exist_ok=True)


def print_table(headers: list[str], rows: list[list]) -> None:
    cells = [headers] + [[str(c) for c in r] for r in rows]
    widths = [max(len(r[i]) for r in cells) for i in range(len(headers))]
    for n, row in enumerate(cells):
        print("  " + "  ".join(c.ljust(w) for c, w in zip(row, widths)))
        if n == 0:
            print("  " + "  ".join("-" * w for w in widths))


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    import origin_dataset  # imported here: it imports from this module

    parser = argparse.ArgumentParser(description="Build the photo classifier dataset.")
    add_task_argument(parser)
    parser.add_argument(
        "--per-class", type=int, help="max images per class (default 1200; 1500 with --task origin)"
    )
    parser.add_argument("--seed", type=int, default=42, help="random seed (default 42)")
    parser.add_argument(
        "--out", type=Path, help="output folder (default ml/data; ml/data_origin with --task origin)"
    )
    parser.add_argument(
        "--skip-download",
        action="store_true",
        help="use only our own photos from ml/extra (ml/extra_origin with --task origin)",
    )
    parser.add_argument(
        "--holdout-source",
        choices=[*origin_dataset.SOURCES, "none"],
        help=f"--task origin: put all images of this source in the test split only "
        f"(default {origin_dataset.DEFAULT_HOLDOUT}; none: no held-out source)",
    )
    args = parser.parse_args(argv)
    args.out = args.out or task_settings(args.task).data_dir
    if args.task == "origin":
        args.per_class = args.per_class or origin_dataset.DEFAULT_PER_CLASS
        holdout = args.holdout_source or origin_dataset.DEFAULT_HOLDOUT
        args.holdout_source = None if holdout == "none" else holdout
    else:
        if args.holdout_source:
            parser.error("--holdout-source is only for --task origin")
        args.per_class = args.per_class or 1200
    if args.per_class < 1:
        parser.error("--per-class must be at least 1")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    use_task(args.task)
    holdout = None
    if args.task == "origin":
        import origin_dataset

        classes = list(origin_dataset.BUILT_CLASSES)
        sources = origin_dataset.make_sources(own_folder())
        print(f"Own photos from {EXTRA_DIR}:")
        own = load_own_photos(
            EXTRA_DIR,
            classes,
            lambda path, label, src, name: origin_dataset.make_origin_item(path, label, src, name, args.seed),
        )
        if args.skip_download:
            pool = UniquePool()
            for item in own:
                pool.add(item)
            sources[OWN].status = "ok"
            for key in origin_dataset.SOURCES:
                sources[key].status = "skipped (--skip-download)"
        else:
            pool = origin_dataset.collect(args, sources, own)
            holdout = args.holdout_source
        missing = [c for c in CLASSES if c not in classes]
        if missing:
            print(f"\nNo source yet for: {', '.join(missing)} (no folder is written for it)")
    else:
        classes = list(CLASSES)
        sources = make_sources()
        pool = collect(args, sources)
    chosen = pool.items
    splits = split_items(chosen, args.seed, holdout=holdout, classes=classes)

    print(f"\nWriting to {args.out} ...")
    args.out.mkdir(parents=True, exist_ok=True)
    write_dataset(args.out, splits, classes)

    for item in chosen:
        sources[item.source].used[item.label] += 1

    split_counts = {s: {c: sum(1 for i in items if i.label == c) for c in classes} for s, items in splits.items()}
    checked = len(chosen) + sum(pool.removed.values())
    stats = {
        "seed": args.seed,
        "per_class": args.per_class,
        "classes": {c: sum(split_counts[s][c] for s in SPLITS) for c in classes},
        "splits": split_counts,
        "sources": {key: dict(src.used) for key, src in sources.items() if src.used},
        "candidates": checked,
        "duplicates_removed": {"exact": pool.removed["exact"], "near": pool.removed["near"]},
    }
    source_splits = {
        key: {s: sum(1 for i in splits[s] if i.source == key) for s in SPLITS} for key, src in sources.items() if src.used
    }
    if args.task == "origin":
        stats["task"] = "origin"
        stats["holdout_source"] = holdout
        stats["source_splits"] = source_splits
        stats["image_format"] = {
            "format": "RGB JPEG in sRGB, no metadata",
            "max_side": origin_dataset.MAX_SIDE,
            "jpeg_quality": [origin_dataset.QUALITY_MIN, origin_dataset.QUALITY_MAX],
        }
    (args.out / "stats.json").write_text(json.dumps(stats, indent=2, ensure_ascii=False), encoding="utf-8")

    source_rows = [
        {
            "name": s.name,
            "link": s.link,
            "license": s.license,
            "images_used": sum(s.used.values()),
            "per_class": dict(s.used),
            "status": s.status,
            **({"note": s.note} if s.note else {}),
        }
        for s in sources.values()
    ]
    (args.out / "sources.json").write_text(json.dumps(source_rows, indent=2, ensure_ascii=False), encoding="utf-8")

    print(f"\nImages checked: {checked}, duplicates removed: {pool.removed['exact']} exact, {pool.removed['near']} near")
    print("\nImages per class and split:")
    print_table(
        ["class", *SPLITS, "total"],
        [[c, *(split_counts[s][c] for s in SPLITS), stats["classes"][c]] for c in classes]
        + [["total", *(len(splits[s]) for s in SPLITS), len(chosen)]],
    )
    print("\nImages per source:")
    print_table(
        ["source", *classes, "total"],
        [[s.name, *(s.used[c] for c in classes), sum(s.used.values())] for s in sources.values()],
    )
    if args.task == "origin":
        print("\nImages per source and split" + (f" ({holdout} is held out: test only)" if holdout else "") + ":")
        print_table(["source", *SPLITS], [[key, *(n[s] for s in SPLITS)] for key, n in source_splits.items()])
    print("\nSources:")
    print_table(
        ["dataset", "license", "used", "status", "link"],
        [
            [s.name, s.license or ("unknown" if s.status == "ok" else "-"), sum(s.used.values()), s.status[:40], s.link]
            for s in sources.values()
        ],
    )

    warnings = [w for s in sources.values() if s.status == "ok" and (w := license_warning(s))]
    warnings += [f"class '{c}' has no images" for c in classes if stats["classes"][c] == 0]
    warnings += [
        f"class '{c}' has only {stats['classes'][c]} images (target {args.per_class})"
        for c in classes
        if 0 < stats["classes"][c] < args.per_class and not args.skip_download
    ]
    for w in warnings:
        print(f"WARNING: {w}")
    print(f"\nSaved {args.out / 'stats.json'} and {args.out / 'sources.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
