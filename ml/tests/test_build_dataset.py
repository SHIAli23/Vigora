"""Tests for the dedup and split steps of build_dataset.py.

Uses small generated images only; nothing is downloaded.
"""

import io
import random

from PIL import Image, ImageEnhance

import build_dataset as bd
from build_dataset import OWN, Item, UniquePool, dedupe, make_item, split_items
from classes import CLASSES


def pattern(seed: int, size=(320, 240)) -> Image.Image:
    """A random block pattern; different seeds give clearly different images."""
    rng = random.Random(seed)
    small = Image.new("RGB", (12, 9))
    small.putdata([tuple(rng.randrange(256) for _ in range(3)) for _ in range(12 * 9)])
    return small.resize(size, Image.Resampling.NEAREST)


def item(seed: int, label="fire", source="firesmoke", name=None) -> Item:
    return make_item(pattern(seed), label, source, name or f"{source}_{seed}")


def fake(label: str, source: str, n: int, start: int = 0) -> list[Item]:
    """Cheap items for split/select tests (the hash is not used there)."""
    return [Item(label, source, f"{source}_{label}_{i}", b"", i) for i in range(start, start + n)]


# ------------------------------------------------------------------ images


def test_to_jpeg_makes_rgb_and_limits_size():
    big = Image.new("RGBA", (2000, 1000), (255, 0, 0, 128))
    converted = make_item(big, "fire", OWN, "x")
    out = Image.open(io.BytesIO(converted.jpeg))
    assert out.format == "JPEG"
    assert out.mode == "RGB"
    assert max(out.size) == bd.MAX_SIDE
    assert out.size == (512, 256)


def test_small_images_are_not_enlarged():
    out = Image.open(io.BytesIO(make_item(pattern(1, (200, 100)), "fire", OWN, "x").jpeg))
    assert out.size == (200, 100)


# ------------------------------------------------------------------- dedup


def test_dedupe_removes_exact_duplicates():
    a, b = item(1), item(1, name="copy")
    kept, removed = dedupe([a, b])
    assert kept == [a]
    assert removed["exact"] == 1


def test_dedupe_removes_near_duplicates():
    original = pattern(7)
    edited = ImageEnhance.Brightness(original.resize((300, 225))).enhance(1.05)
    a = make_item(original, "fire", "firesmoke", "a")
    b = make_item(edited, "fire", "firesmoke", "b")
    assert a.jpeg != b.jpeg
    kept, removed = dedupe([a, b])
    assert kept == [a]
    assert removed["near"] == 1


def test_dedupe_keeps_different_images():
    items = [item(seed) for seed in range(20)]
    kept, removed = dedupe(items)
    assert kept == items
    assert sum(removed.values()) == 0


def test_dedupe_keeps_own_photo_over_downloaded_copy():
    own = item(3, source=OWN, name="own")
    downloaded = item(3, source="firesmoke", name="downloaded")
    kept, _ = dedupe([own, downloaded])
    assert [i.name for i in kept] == ["own"]


def test_dedupe_works_across_classes():
    kept, _ = dedupe([item(5, label="accident"), item(5, label="normal")])
    assert len(kept) == 1


# --------------------------------------------------------------- top-up


def test_take_skips_duplicates_and_keeps_going_until_enough_unique():
    pool = UniquePool()
    # 3 unique images, each followed by an exact copy, then more unique ones.
    stream = [item(s, name=f"{s}_{n}") for s in range(3) for n in range(2)] + [item(s) for s in range(10, 20)]
    got = pool.take(iter(stream), need=5)
    assert got == 5
    assert pool.removed["exact"] == 3
    assert len(pool.items) == 5


def test_take_stops_reading_once_enough():
    pool = UniquePool()
    stream = iter([item(s) for s in range(10)])
    assert pool.take(stream, need=4) == 4
    assert len(list(stream)) == 6  # the rest were never read


def test_take_reports_when_the_source_runs_out():
    pool = UniquePool()
    assert pool.take(iter([item(1), item(1, name="copy"), item(2)]), need=5) == 2


def test_take_refuses_duplicates_of_own_photos():
    pool = UniquePool()
    pool.add(item(4, source=OWN, name="own"))
    assert pool.take(iter([item(4, name="downloaded"), item(5)]), need=1) == 1
    assert [i.name for i in pool.items] == ["own", "firesmoke_5"]


# ------------------------------------------------------------------- split


def test_split_is_80_10_10_per_class():
    items = [i for c in CLASSES for i in fake(c, "src", 100)]
    splits = split_items(items, seed=42)
    for label in CLASSES:
        counts = {s: sum(i.label == label for i in splits[s]) for s in bd.SPLITS}
        assert counts == {"train": 80, "val": 10, "test": 10}


def test_split_puts_half_of_own_photos_in_test_and_rest_in_train():
    items = fake("fire", "src", 20) + fake("fire", OWN, 6) + fake("accident", OWN, 3)
    splits = split_items(items, seed=42)
    own_in = {s: sum(i.source == OWN for i in splits[s]) for s in bd.SPLITS}
    assert own_in == {"train": 4, "val": 0, "test": 5}  # 3 of 6 fire + 2 of 3 accident in test


def test_split_uses_every_item_exactly_once():
    items = [i for c in CLASSES for i in fake(c, "src", 37)] + fake("normal", OWN, 5)
    splits = split_items(items, seed=1)
    names = [i.name for s in bd.SPLITS for i in splits[s]]
    assert sorted(names) == sorted(i.name for i in items)


def test_split_is_repeatable_with_the_same_seed():
    items = [i for c in CLASSES for i in fake(c, "src", 30)]
    first = {s: [i.name for i in v] for s, v in split_items(items, seed=42).items()}
    again = {s: [i.name for i in v] for s, v in split_items(list(reversed(items)), seed=42).items()}
    other = {s: [i.name for i in v] for s, v in split_items(items, seed=7).items()}
    assert first == again
    assert first != other
