"""Tests for train.py with a tiny random ViT and a few generated photos (nothing is downloaded)."""

import json
import random
from pathlib import Path

import pytest

torch = pytest.importorskip("torch")
pytest.importorskip("transformers")
pytest.importorskip("datasets")

import train  # noqa: E402
from classes import CLASSES  # noqa: E402

COLORS = {"fire": (220, 60, 20), "accident": (90, 90, 110), "normal": (60, 160, 70)}
PHOTOS = {"train": 6, "val": 2, "test": 2}  # per class


@pytest.fixture(scope="session")
def tiny_model(tmp_path_factory) -> Path:
    from transformers import ViTConfig, ViTForImageClassification, ViTImageProcessor

    folder = tmp_path_factory.mktemp("tiny-vit")
    config = ViTConfig(
        image_size=32,
        patch_size=16,
        hidden_size=16,
        num_hidden_layers=1,
        num_attention_heads=2,
        intermediate_size=32,
    )
    torch.manual_seed(0)
    ViTForImageClassification(config).save_pretrained(folder)
    ViTImageProcessor(size={"height": 32, "width": 32}).save_pretrained(folder)
    return folder


def make_photo(path: Path, color, seed: int) -> None:
    from PIL import Image

    rnd = random.Random(seed)
    img = Image.new("RGB", (40, 40), tuple(max(0, min(255, c + rnd.randint(-30, 30))) for c in color))
    for _ in range(20):
        img.putpixel((rnd.randrange(40), rnd.randrange(40)), (rnd.randrange(256),) * 3)
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path)


@pytest.fixture
def tiny_data(tmp_path) -> Path:
    data = tmp_path / "data"
    seed = 0
    for split, n in PHOTOS.items():
        for c in CLASSES:
            for i in range(n):
                seed += 1
                make_photo(data / split / c / f"{c}_{i}.png", COLORS[c], seed)
    return data


def run(tiny_model, data, out, *extra) -> int:
    return train.main(["--model", str(tiny_model), "--data", str(data), "--out", str(out), "--batch-size", "4", *extra])


def files(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir() if p.is_file())


class CountCalls:
    def __init__(self, fn):
        self.fn, self.calls = fn, 0

    def __call__(self, *args, **kwargs):
        self.calls += 1
        return self.fn(*args, **kwargs)


# ------------------------------------------------------------ feature cache


def test_cache_is_reused_for_the_same_key_and_recomputed_otherwise(tmp_path):
    feats, labels = torch.randn(5, 16), torch.tensor([0, 1, 2, 0, 1])
    compute = CountCalls(lambda: (feats, labels))

    x, y, reused = train.load_or_compute_features(tmp_path, "train", "key-a", compute)
    assert not reused and compute.calls == 1
    assert (tmp_path / "train.pt").exists()

    x, y, reused = train.load_or_compute_features(tmp_path, "train", "key-a", compute)
    assert reused and compute.calls == 1
    assert torch.equal(x, feats) and torch.equal(y, labels)

    _, _, reused = train.load_or_compute_features(tmp_path, "train", "key-b", compute)
    assert not reused and compute.calls == 2


def test_broken_cache_file_is_recomputed(tmp_path):
    (tmp_path / "val.pt").write_bytes(b"not a torch file")
    compute = CountCalls(lambda: (torch.zeros(2, 4), torch.tensor([0, 1])))
    _, _, reused = train.load_or_compute_features(tmp_path, "val", "k", compute)
    assert not reused and compute.calls == 1


def test_data_fingerprint_changes_when_a_photo_is_added(tiny_data):
    before = train.data_fingerprint(tiny_data)
    assert train.data_fingerprint(tiny_data) == before
    make_photo(tiny_data / "train" / "fire" / "new.png", COLORS["fire"], 999)
    assert train.data_fingerprint(tiny_data) != before


def test_fast_reuses_cached_features_on_the_next_run(tiny_model, tiny_data, tmp_path, monkeypatch, capsys):
    out = tmp_path / "out"
    extract = CountCalls(train.extract_features)
    monkeypatch.setattr(train, "extract_features", extract)

    assert run(tiny_model, tiny_data, out, "--fast", "--epochs", "2") == 0
    assert extract.calls == 3  # train, validation, test
    assert sorted(p.name for p in (out / "features").iterdir()) == ["test.pt", "train.pt", "validation.pt"]

    assert run(tiny_model, tiny_data, out, "--fast", "--epochs", "2") == 0
    assert extract.calls == 3  # nothing computed again
    assert "Reusing the cached image features" in capsys.readouterr().out

    # Changing the data invalidates the cache.
    make_photo(tiny_data / "test" / "normal" / "new.png", COLORS["normal"], 1234)
    assert run(tiny_model, tiny_data, out, "--fast", "--epochs", "2") == 0
    assert extract.calls == 6


# ------------------------------------------------------------- output files


def test_fast_saves_the_same_files_as_full_training(tiny_model, tiny_data, tmp_path):
    full, fast = tmp_path / "full", tmp_path / "fast"
    assert run(tiny_model, tiny_data, full, "--epochs", "1") == 0
    assert run(tiny_model, tiny_data, fast, "--fast", "--epochs", "3") == 0

    assert files(full) == files(fast)
    assert set(train.MODEL_FILES) | {"metrics.json", "confusion_matrix.png", "training_curve.png"} <= set(files(fast))
    assert not (full / "checkpoints").exists()

    m_full = json.loads((full / "metrics.json").read_text(encoding="utf-8"))
    m_fast = json.loads((fast / "metrics.json").read_text(encoding="utf-8"))
    assert m_full.keys() == m_fast.keys()
    assert m_full["test"].keys() == m_fast["test"].keys()
    assert m_full["training"]["mode"] == "full" and m_fast["training"]["mode"] == "fast"
    assert m_fast["dataset"] == {"train": 18, "validation": 6, "test": 6}
    assert "only the classification layer" in train.build_model_card("u/m", m_fast, tiny_data)

    # The saved --fast model is the unchanged base plus the trained layer, loadable by evaluate.py.
    from transformers import AutoModelForImageClassification

    from evaluate import load_model

    base = AutoModelForImageClassification.from_pretrained(tiny_model)
    saved = AutoModelForImageClassification.from_pretrained(fast)
    for name, p in base.vit.state_dict().items():
        assert torch.equal(p, saved.vit.state_dict()[name]), name
    assert saved.config.id2label == {i: c for i, c in enumerate(CLASSES)}
    _, _, order = load_model(str(fast))
    assert order == [0, 1, 2]


def test_freeze_backbone_trains_only_the_last_layer(tiny_model, tiny_data, tmp_path):
    out = tmp_path / "frozen"
    assert run(tiny_model, tiny_data, out, "--freeze-backbone", "--epochs", "1") == 0
    from transformers import AutoModelForImageClassification

    base = AutoModelForImageClassification.from_pretrained(tiny_model)
    saved = AutoModelForImageClassification.from_pretrained(out)
    for name, p in base.vit.state_dict().items():
        assert torch.equal(p, saved.vit.state_dict()[name]), name
    assert json.loads((out / "metrics.json").read_text(encoding="utf-8"))["training"]["mode"] == "freeze-backbone"


# ------------------------------------------------------------------ Ctrl+C


class PressedCtrlC(train.GracefulStop):
    def __enter__(self):
        super().__enter__()
        self.requested = True
        return self


@pytest.mark.parametrize("mode", [["--fast"], []])
def test_ctrl_c_stops_without_replacing_the_model(tiny_model, tiny_data, tmp_path, monkeypatch, capsys, mode):
    monkeypatch.setattr(train, "GracefulStop", PressedCtrlC)
    out = tmp_path / "out"
    assert run(tiny_model, tiny_data, out, *mode, "--epochs", "1") == 130
    assert not (out / "config.json").exists()
    assert "Training stopped (Ctrl+C)" in capsys.readouterr().out


def test_parse_args_defaults_per_mode(tiny_data):
    fast = train.parse_args(["--data", str(tiny_data), "--fast"])
    assert (fast.mode, fast.epochs, fast.lr) == ("fast", 20, 1e-3)
    full = train.parse_args(["--data", str(tiny_data)])
    assert (full.mode, full.epochs, full.lr) == ("full", 4, 5e-5)
    with pytest.raises(SystemExit):
        train.parse_args(["--data", str(tiny_data), "--fast", "--freeze-backbone"])
