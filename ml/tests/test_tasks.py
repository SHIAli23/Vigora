"""Tests for the --task option: the settings of each task and the defaults of the scripts."""

from pathlib import Path

import pytest

import build_dataset
import classes
import evaluate
import origin_classes
from tasks import ML_DIR, TASKS, task_settings


def test_incident_settings_are_the_original_ones():
    task = task_settings("incident")
    assert task.classes is classes
    assert task.classes.CLASSES == ["fire", "accident", "normal"]
    assert task.model_name == "google/vit-base-patch16-224-in21k"
    assert task.data_dir == ML_DIR / "data"
    assert task.out_dir == ML_DIR / "outputs"
    assert task.extra_dir == ML_DIR / "extra"
    assert task.downloads
    assert task_settings() == task  # incident is the default


def test_origin_settings():
    task = task_settings("origin")
    assert task.classes is origin_classes
    assert task.classes.CLASSES == ["real", "ai", "internet"]
    assert task.model_name == "Ateeqq/ai-vs-human-image-detector"
    assert task.data_dir == ML_DIR / "data_origin"
    assert task.out_dir == ML_DIR / "outputs_origin"
    assert task.extra_dir == ML_DIR / "extra_origin"
    assert not task.downloads


def test_origin_classes_module():
    assert origin_classes.LABELS_BG == {"real": "снимка от мястото", "ai": "генерирана", "internet": "от интернет"}
    assert origin_classes.ID2LABEL == {0: "real", 1: "ai", 2: "internet"}
    assert origin_classes.LABEL2ID == {"real": 0, "ai": 1, "internet": 2}
    assert "hardest" in origin_classes.__doc__


def test_tasks_never_share_folders():
    a, b = (task_settings(t) for t in TASKS)
    assert {a.data_dir, a.out_dir, a.extra_dir}.isdisjoint({b.data_dir, b.out_dir, b.extra_dir})


def test_unknown_task_is_rejected():
    with pytest.raises(ValueError):
        task_settings("weather")


# ------------------------------------------------------ script defaults


def test_build_dataset_defaults():
    assert build_dataset.parse_args([]).out == ML_DIR / "data"
    assert build_dataset.parse_args([]).task == "incident"
    assert build_dataset.parse_args(["--task", "origin"]).out == ML_DIR / "data_origin"
    assert build_dataset.parse_args(["--task", "origin", "--out", "x"]).out == Path("x")
    with pytest.raises(SystemExit):
        build_dataset.parse_args(["--task", "weather"])


def test_evaluate_defaults(tmp_path):
    (tmp_path / "test").mkdir()
    for task, out in (("incident", "outputs"), ("origin", "outputs_origin")):
        args = evaluate.parse_args(["--task", task, "--data", str(tmp_path)])
        assert args.model == str(ML_DIR / out)
        assert args.out == ML_DIR / out
    assert evaluate.parse_args(["--data", str(tmp_path)]).task == "incident"


@pytest.fixture
def restore_incident():
    yield
    build_dataset.use_task("incident")
    evaluate.use_task("incident")


def test_use_task_switches_classes_and_back(restore_incident):
    build_dataset.use_task("origin")
    evaluate.use_task("origin")
    assert build_dataset.CLASSES == evaluate.CLASSES == ["real", "ai", "internet"]
    assert build_dataset.EXTRA_DIR == ML_DIR / "extra_origin"
    assert evaluate.LABELS_BG["ai"] == "генерирана"

    build_dataset.use_task("incident")
    evaluate.use_task("incident")
    assert build_dataset.CLASSES == evaluate.CLASSES == classes.CLASSES
    assert build_dataset.EXTRA_DIR == ML_DIR / "extra"


def test_build_dataset_origin_uses_only_own_photos(tmp_path, monkeypatch, restore_incident):
    import random
    from dataclasses import replace

    from PIL import Image

    extra = tmp_path / "extra_origin"
    for i, label in enumerate(origin_classes.CLASSES):
        rng = random.Random(i)
        small = Image.new("RGB", (8, 6))
        small.putdata([tuple(rng.randrange(256) for _ in range(3)) for _ in range(48)])
        (extra / label).mkdir(parents=True)
        small.resize((64, 48), Image.Resampling.NEAREST).save(extra / label / f"{label}.png")
    monkeypatch.setattr(build_dataset, "task_settings", lambda t: replace(task_settings(t), extra_dir=extra))

    out = tmp_path / "data_origin"
    assert build_dataset.main(["--task", "origin", "--out", str(out)]) == 0
    assert sorted(p.name for p in (out / "test").iterdir()) == sorted(origin_classes.CLASSES)
    assert all(len(list((out / "test" / c).iterdir())) == 1 for c in origin_classes.CLASSES)


# ------------------------------------------------------ train.py (needs torch)


def test_train_defaults(tmp_path):
    pytest.importorskip("torch")
    import train

    for folder in ("train", "val", "test"):
        (tmp_path / folder).mkdir()
    args = train.parse_args(["--data", str(tmp_path)])
    assert (args.task, args.model, args.out) == ("incident", "google/vit-base-patch16-224-in21k", ML_DIR / "outputs")
    args = train.parse_args(["--task", "origin", "--data", str(tmp_path)])
    assert (args.model, args.out) == ("Ateeqq/ai-vs-human-image-detector", ML_DIR / "outputs_origin")
    with pytest.raises(SystemExit):
        train.parse_args(["--task", "origin", "--data", str(tmp_path), "--push-to-hub", "--repo", "u/m"])


def test_origin_transforms_crop_at_full_size_without_color_changes():
    torch = pytest.importorskip("torch")
    pytest.importorskip("torchvision")
    from PIL import Image
    pytest.importorskip("transformers")
    from transformers import ViTImageProcessor

    import train

    processor = ViTImageProcessor(size={"height": 32, "width": 32}, image_mean=[0.5] * 3, image_std=[0.5] * 3)
    train_tf, eval_tf = train.make_transforms(processor, "origin")

    # A flat color stays exactly that color: no jitter.
    flat = Image.new("RGB", (120, 80), (200, 100, 50))
    for tf in (train_tf, eval_tf):
        px = tf({"image": [flat]})["pixel_values"][0]
        assert px.shape == (3, 32, 32)
        expected = torch.tensor([200, 100, 50]) / 255 * 2 - 1
        assert torch.allclose(px.mean(dim=(1, 2)), expected, atol=1e-3)

    # The crop is square and (almost) the shorter side, taken before any resize.
    crop = train.RandomSquareCrop(0.9)
    for _ in range(20):
        w, h = crop(flat).size
        assert w == h and 72 <= w <= 80
    assert train.center_square_crop(flat).size == (80, 80)


def test_incident_transforms_are_unchanged():
    pytest.importorskip("torchvision")
    from torchvision import transforms as T
    pytest.importorskip("transformers")
    from transformers import ViTImageProcessor

    import train

    processor = ViTImageProcessor(size={"height": 32, "width": 32})
    seen = []
    real_compose = T.Compose

    def spy(steps):
        seen.append([type(s).__name__ for s in steps])
        return real_compose(steps)

    T.Compose = spy
    try:
        train.make_transforms(processor)
    finally:
        T.Compose = real_compose
    assert seen == [
        ["RandomResizedCrop", "RandomHorizontalFlip", "ColorJitter", "ToTensor", "Normalize"],
        ["Resize", "CenterCrop", "ToTensor", "Normalize"],
    ]
