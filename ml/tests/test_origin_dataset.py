"""Tests for the photo origin dataset (build_dataset.py --task origin); nothing is downloaded."""

import io
import json
import random
import zipfile
from collections import Counter

import pytest
from PIL import Image, ImageCms

import build_dataset as bd
import origin_dataset as od
from build_dataset import Item, UniquePool, split_items


def pattern(seed: int, size=(320, 240), mode="RGB") -> Image.Image:
    """A random block pattern; different seeds give clearly different images."""
    rng = random.Random(seed)
    small = Image.new("RGB", (12, 9))
    small.putdata([tuple(rng.randrange(256) for _ in range(3)) for _ in range(12 * 9)])
    return small.resize(size, Image.Resampling.NEAREST).convert(mode)


def encode(img: Image.Image, fmt: str, **kw) -> bytes:
    buf = io.BytesIO()
    img.save(buf, fmt, **kw)
    return buf.getvalue()


def convert(data, seed=0, name="x") -> Image.Image:
    item = od.make_origin_item(data, "ai", "src", name, seed)
    out = Image.open(io.BytesIO(item.jpeg))
    out.load()
    return out


def quality_of(img: Image.Image) -> int | None:
    """The JPEG quality whose quantization tables match the image (Pillow's own encoder)."""
    for q in range(1, 101):
        ref = Image.open(io.BytesIO(encode(Image.new("RGB", (8, 8)), "JPEG", quality=q)))
        if ref.quantization == img.quantization:
            return q
    return None


# ------------------------------------------------------- format equalisation


@pytest.mark.parametrize(
    "fmt,mode,size,expected",
    [
        ("PNG", "RGB", (2000, 1500), (1024, 768)),  # big PNG: shrunk
        ("PNG", "RGBA", (800, 2400), (341, 1024)),  # transparent, tall
        ("WEBP", "RGB", (1280, 640), (1024, 512)),
        ("JPEG", "RGB", (640, 427), (640, 427)),  # small: never enlarged
        ("PNG", "L", (300, 200), (300, 200)),  # grayscale becomes RGB
        ("PNG", "P", (512, 512), (512, 512)),
    ],
)
def test_every_image_becomes_an_rgb_jpeg_of_at_most_1024px(fmt, mode, size, expected):
    out = convert(encode(pattern(1, size, mode), fmt))
    assert out.format == "JPEG"
    assert out.mode == "RGB"
    assert out.size == expected
    assert max(out.size) <= od.MAX_SIDE


def test_jpeg_quality_is_random_between_80_and_95_and_fixed_by_the_seed():
    qualities = [od.jpeg_quality(42, "src", f"img{i}") for i in range(300)]
    assert min(qualities) >= 80 and max(qualities) <= 95
    assert len(set(qualities)) == 16  # every value is used
    assert qualities == [od.jpeg_quality(42, "src", f"img{i}") for i in range(300)]
    assert qualities != [od.jpeg_quality(7, "src", f"img{i}") for i in range(300)]

    data = encode(pattern(3), "PNG")
    for name in ("a", "b", "c"):
        assert quality_of(convert(data, seed=42, name=name)) == od.jpeg_quality(42, "src", name)


def test_png_and_jpeg_of_the_same_picture_come_out_alike():
    """The file format of the source can't be told from the result."""
    img = pattern(5, (900, 600))
    from_png = convert(encode(img, "PNG"))
    from_jpeg = convert(encode(img, "JPEG", quality=100, subsampling=0))
    assert from_png.size == from_jpeg.size
    assert from_png.quantization == from_jpeg.quantization
    assert sorted(from_png.info) == sorted(from_jpeg.info)


# ------------------------------------------------------------------ metadata


def test_metadata_is_removed():
    exif = Image.Exif()
    exif[0x010F] = "PhoneMaker"  # Make
    exif[0x0110] = "Phone X"  # Model
    exif[0x0131] = "Some Generator 3"  # Software
    icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    data = encode(pattern(2, (600, 400)), "JPEG", exif=exif, icc_profile=icc, comment=b"made by a generator", dpi=(300, 300))
    src = Image.open(io.BytesIO(data))
    assert src.getexif() and src.info.get("icc_profile") and src.info.get("comment")

    out = convert(data)
    assert not out.getexif()
    assert "exif" not in out.info
    assert "icc_profile" not in out.info
    assert "comment" not in out.info
    assert "dpi" not in out.info
    assert b"PhoneMaker" not in od.make_origin_item(data, "ai", "src", "x", 0).jpeg
    assert b"generator" not in od.make_origin_item(data, "ai", "src", "x", 0).jpeg


def test_png_text_chunks_are_removed():
    from PIL.PngImagePlugin import PngInfo

    info = PngInfo()
    info.add_text("parameters", "a prompt, Steps: 20, Sampler: Euler, Model: sd")
    item = od.make_origin_item(encode(pattern(4), "PNG", pnginfo=info), "ai", "src", "x", 0)
    assert b"prompt" not in item.jpeg and b"Sampler" not in item.jpeg


def test_exif_rotation_is_applied_before_it_is_dropped():
    exif = Image.Exif()
    exif[0x0112] = 6  # rotate 90 degrees
    out = convert(encode(pattern(6, (400, 300)), "JPEG", exif=exif))
    assert out.size == (300, 400)
    assert not out.getexif()


# ------------------------------------------------------------------ balance


def fake_stream(source: str, label: str, n: int, start: int):
    rng = random.Random(start)
    for i in range(n):
        yield Item(label, source, f"{source}_{i}", f"{source}-{i}".encode(), rng.getrandbits(64))


def test_sources_are_mixed_evenly():
    pool = UniquePool()
    streams = {k: fake_stream(k, "ai", 500, s) for s, k in enumerate(("gen_a", "gen_b", "gen_c"))}
    got = od.take_evenly(pool, streams, 90)
    assert got == Counter({"gen_a": 30, "gen_b": 30, "gen_c": 30})


def test_a_small_source_gives_what_it_has_and_the_others_fill_its_share():
    pool = UniquePool()
    streams = {"big_a": fake_stream("big_a", "ai", 500, 1), "big_b": fake_stream("big_b", "ai", 500, 2),
               "small": fake_stream("small", "ai", 4, 3)}
    got = od.take_evenly(pool, streams, 100)
    assert got["small"] == 4
    assert got["big_a"] + got["big_b"] == 96
    assert abs(got["big_a"] - got["big_b"]) <= 1


def test_duplicates_do_not_count_and_a_failing_source_is_skipped():
    pool = UniquePool()
    copies = [Item("ai", "dups", "d", b"same", 123)] * 10

    def broken():
        yield Item("ai", "broken", "b0", b"b0", 999)
        raise OSError("connection lost")

    errors = []
    streams = {"ok": fake_stream("ok", "ai", 100, 1), "dups": iter(copies), "broken": broken()}
    got = od.take_evenly(pool, streams, 20, on_error=lambda k, e: errors.append(k))
    assert sum(got.values()) == 20 == len(pool.items)
    assert got["dups"] == 1 and got["broken"] == 1
    assert errors == ["broken"]


def fake_open_stream(key: str, seed: int):
    label = od.SOURCES[key][0]
    rng = random.Random(f"{seed}:{key}")
    for i in range(400):
        yield Item(label, key, f"{key}_{i}", f"{key}-{i}".encode(), rng.getrandbits(64))


@pytest.fixture
def origin_build(tmp_path, monkeypatch):
    monkeypatch.setattr(od, "open_stream", fake_open_stream)
    monkeypatch.setattr(od, "read_license", lambda repo: "mit")
    out = tmp_path / "data_origin"

    def run(*extra):
        assert bd.main(["--task", "origin", "--out", str(out), "--per-class", "100", *extra]) == 0
        return out, json.loads((out / "stats.json").read_text(encoding="utf-8"))

    yield run
    bd.use_task("incident")


def test_build_balances_the_classes_and_mixes_the_sources(origin_build):
    out, stats = origin_build("--holdout-source", "none")
    assert stats["classes"] == {"real": 100, "ai": 100}
    assert stats["sources"]["julienlucas_real"] == {"real": 50} and stats["sources"]["susy_coco"] == {"real": 50}
    assert {k: v["ai"] for k, v in stats["sources"].items() if "ai" in v} == {
        "julienlucas_fake": 34, "susy_dalle3": 33, "susy_diffusiondb": 33
    }
    assert sorted(p.name for p in (out / "train").iterdir()) == ["ai", "real"]
    for c in ("real", "ai"):
        assert {s: stats["splits"][s][c] for s in bd.SPLITS} == {"train": 80, "val": 10, "test": 10}


def test_the_holdout_source_goes_only_to_test(origin_build):
    out, stats = origin_build()  # default: the DALL-E 3 images
    assert stats["holdout_source"] == "susy_dalle3"
    assert stats["source_splits"]["susy_dalle3"] == {"train": 0, "val": 0, "test": 10}
    for s in ("train", "val"):
        assert not any(p.name.startswith("susy_dalle3") for p in (out / s / "ai").iterdir())
    # train and val stay balanced; the held-out images come on top in test
    assert stats["splits"]["train"] == {"real": 80, "ai": 80}
    assert stats["splits"]["test"] == {"real": 10, "ai": 20}

    sources = {s["name"]: s for s in json.loads((out / "sources.json").read_text(encoding="utf-8"))}
    assert sources[f"{od.SUSY_REPO} (dalle-3-images)"]["images_used"] == 10
    assert sources[f"{od.SUSY_REPO} (coco)"]["license"] == "cc-by-4.0"


def test_split_sends_the_holdout_source_to_test_only():
    items = [Item("ai", src, f"{src}_{i}", b"", i) for src in ("gen_a", "gen_b") for i in range(50)]
    items += [Item("real", "cam", f"cam_{i}", b"", i) for i in range(100)]
    splits = split_items(items, seed=42, holdout="gen_b", classes=["real", "ai"])
    assert sum(i.source == "gen_b" for i in splits["test"]) == 50
    assert not any(i.source == "gen_b" for s in ("train", "val") for i in splits[s])
    assert sorted(i.name for s in bd.SPLITS for i in splits[s]) == sorted(i.name for i in items)


def test_holdout_source_option():
    assert bd.parse_args(["--task", "origin"]).holdout_source == "susy_dalle3"
    assert bd.parse_args(["--task", "origin"]).per_class == 1500
    assert bd.parse_args(["--task", "origin", "--holdout-source", "none"]).holdout_source is None
    assert bd.parse_args([]).per_class == 1200
    with pytest.raises(SystemExit):
        bd.parse_args(["--holdout-source", "susy_dalle3"])  # model 1 has no held-out source


# ------------------------------------------------------------------ zip reads


@pytest.mark.parametrize("compression", [zipfile.ZIP_DEFLATED, zipfile.ZIP_STORED])
def test_read_zip_member_reads_only_the_bytes_of_one_file(compression):
    buf = io.BytesIO()
    files = {"test/coco/a.jpg": encode(pattern(1), "JPEG"), "test/diffusiondb/b.png": encode(pattern(2), "PNG")}
    with zipfile.ZipFile(buf, "w", compression) as z:
        for name, data in files.items():
            z.writestr(name, data)
    raw = buf.getvalue()
    reads = []

    def read_range(start, end):
        reads.append(end - start)
        return raw[start:end]

    for info in zipfile.ZipFile(io.BytesIO(raw)).infolist():
        reads.clear()
        assert od.read_zip_member(read_range, info) == files[info.filename]
        assert reads == [30, info.compress_size]  # the local header, then just this file's bytes
