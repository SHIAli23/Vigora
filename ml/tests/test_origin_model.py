"""End to end for --task origin: train a tiny random SigLIP on generated photos, then evaluate it.

The tiny base model has a two-class head with the labels of the real base
model (Ateeqq/ai-vs-human-image-detector: 0 = "ai", 1 = "hum"). Nothing is
downloaded.
"""

import json
import random
from pathlib import Path

import pytest

torch = pytest.importorskip("torch")
pytest.importorskip("transformers")
pytest.importorskip("datasets")
pytest.importorskip("sklearn")

import evaluate  # noqa: E402
import train  # noqa: E402
from PIL import Image, ImageFilter  # noqa: E402

# Per split: (class, source) -> photos. The held-out source is only in test.
LAYOUT = {
    "train": {("real", "julienlucas_real"): 4, ("real", "susy_coco"): 4,
              ("ai", "julienlucas_fake"): 4, ("ai", "susy_diffusiondb"): 4},
    "val": {("real", "susy_coco"): 2, ("ai", "susy_diffusiondb"): 2},
    "test": {("real", "julienlucas_real"): 2, ("real", "susy_coco"): 2,
             ("ai", "julienlucas_fake"): 1, ("ai", "susy_diffusiondb"): 1, ("ai", "susy_dalle3"): 2},
}


@pytest.fixture(scope="module")
def tiny_siglip(tmp_path_factory) -> Path:
    from transformers import SiglipConfig, SiglipForImageClassification, SiglipImageProcessor

    folder = tmp_path_factory.mktemp("tiny-siglip")
    config = SiglipConfig(
        vision_config={"image_size": 32, "patch_size": 16, "hidden_size": 16, "num_hidden_layers": 1,
                       "num_attention_heads": 2, "intermediate_size": 32},
        id2label={0: "ai", 1: "hum"},
        label2id={"ai": 0, "hum": 1},
    )
    torch.manual_seed(0)
    SiglipForImageClassification(config).save_pretrained(folder)
    SiglipImageProcessor(size={"height": 32, "width": 32}).save_pretrained(folder)
    return folder


def photo(label: str, seed: int) -> Image.Image:
    """'real': grainy, 'ai': smooth; non-square so the center square crop is used."""
    rng = random.Random(seed)
    img = Image.new("RGB", (60, 44))
    img.putdata([tuple(rng.randrange(256) for _ in range(3)) for _ in range(60 * 44)])
    return img if label == "real" else img.filter(ImageFilter.GaussianBlur(6))


@pytest.fixture
def origin_data(tmp_path) -> Path:
    data = tmp_path / "data_origin"
    seed = 0
    splits = {}
    for split, groups in LAYOUT.items():
        splits[split] = {"real": 0, "ai": 0}
        for (label, source), n in groups.items():
            for i in range(n):
                seed += 1
                path = data / split / label / f"{source}_{i}_{seed}.jpg"
                path.parent.mkdir(parents=True, exist_ok=True)
                photo(label, seed).save(path, quality=90)
                splits[split][label] += 1
    (data / "stats.json").write_text(json.dumps({
        "task": "origin", "holdout_source": "susy_dalle3", "splits": splits,
        "image_format": {"format": "RGB JPEG", "max_side": 1024, "jpeg_quality": [80, 95]},
    }), encoding="utf-8")
    (data / "sources.json").write_text(json.dumps([
        {"name": "HPAI-BSC/SuSy-Dataset (coco)", "link": "https://huggingface.co/datasets/HPAI-BSC/SuSy-Dataset",
         "license": "cc-by-4.0", "images_used": 8, "note": "COCO photos come from Flickr"},
        {"name": "julienlucas/x (real)", "link": "https://huggingface.co/datasets/julienlucas/x",
         "license": "mit", "images_used": 6},
    ]), encoding="utf-8")
    return data


@pytest.fixture(autouse=True)
def back_to_incident():
    yield
    train.use_task("incident")
    evaluate.use_task("incident")


def train_origin(tiny_siglip, data, out, *extra) -> int:
    return train.main(["--task", "origin", "--model", str(tiny_siglip), "--data", str(data), "--out", str(out),
                       "--batch-size", "4", *extra])


# ------------------------------------------------------------------ the head


def test_the_base_head_is_replaced_by_one_with_our_labels(tiny_siglip):
    from transformers import AutoModelForImageClassification

    train.use_task("origin")
    base = AutoModelForImageClassification.from_pretrained(tiny_siglip)
    model = train.load_base_model(str(tiny_siglip))
    assert model.config.id2label == {0: "real", 1: "ai"}
    # Same size as the base head ("ai" / "hum"), so it would have been kept with the wrong meaning.
    assert model.classifier.weight.shape == base.classifier.weight.shape
    assert not torch.equal(model.classifier.weight, base.classifier.weight)
    for name, p in base.vision_model.state_dict().items():
        assert torch.equal(p, model.vision_model.state_dict()[name]), name


def test_a_head_with_our_labels_is_kept(tiny_siglip, tmp_path):
    from transformers import AutoModelForImageClassification

    train.use_task("origin")
    ours = train.load_base_model(str(tiny_siglip))
    ours.save_pretrained(tmp_path / "ours")
    again = train.load_base_model(str(tmp_path / "ours"))  # e.g. training on from our own model
    assert torch.equal(again.classifier.weight, ours.classifier.weight)
    assert AutoModelForImageClassification.from_pretrained(tmp_path / "ours").config.id2label == {0: "real", 1: "ai"}


# ------------------------------------------------------------- end to end


def test_train_fast_then_evaluate_with_compare_base(tiny_siglip, origin_data, tmp_path, capsys):
    out = tmp_path / "outputs_origin"
    assert train_origin(tiny_siglip, origin_data, out, "--fast", "--epochs", "3") == 0
    assert set(train.MODEL_FILES) | {"metrics.json", "confusion_matrix.png", "training_curve.png"} <= {
        p.name for p in out.iterdir()
    }
    metrics = json.loads((out / "metrics.json").read_text(encoding="utf-8"))
    assert metrics["classes"] == ["real", "ai"]
    assert metrics["base_model"] == str(tiny_siglip)
    assert metrics["dataset"] == {"train": 16, "validation": 4, "test": 8}
    assert "--task origin" in capsys.readouterr().out  # the suggested evaluate command

    report = tmp_path / "report"
    assert evaluate.main([
        "--task", "origin", "--model", str(out), "--data", str(origin_data), "--out", str(report),
        "--compare-base", "--base", str(tiny_siglip),
    ]) == 0
    results = json.loads((report / "results.json").read_text(encoding="utf-8"))
    test = results["test"]
    assert test["photos"] == 8 and set(test["per_class"]) == {"real", "ai"}
    assert test["per_source"]["susy_dalle3"] == {**test["per_source"]["susy_dalle3"], "class": "ai", "photos": 2}
    assert set(test["per_source"]) == {"julienlucas_real", "susy_coco", "julienlucas_fake", "susy_diffusiondb",
                                       "susy_dalle3"}
    assert results["held_out"]["source"] == "susy_dalle3" and results["held_out"]["photos"] == 2
    rob = results["robustness"]
    assert (rob["jpeg_quality"], rob["max_side"]) == (70, 1280)
    assert rob["accuracy_before"] == test["accuracy"]
    assert abs(rob["accuracy_drop"] - (test["accuracy"] - rob["accuracy"])) < 1e-9
    base = results["base_model"]
    assert base["model"] == str(tiny_siglip)
    assert 0 <= base["accuracy"] <= 1 and 0 <= base["held_out_accuracy"] <= 1
    assert (report / "confusion_matrix.png").exists()

    text = capsys.readouterr().out
    for part in ("Точност по източник", "Генератор, който моделът не е виждал", "Устойчивост",
                 "Сравнение с базовия модел", "Ограничения:", "НЕ разпознава снимки, свалени от интернет",
                 "никога не отхвърля сигнал", "от двата класа"):
        assert part in text, part


def test_full_training_works_for_the_siglip_base(tiny_siglip, origin_data, tmp_path):
    out = tmp_path / "full"
    assert train_origin(tiny_siglip, origin_data, out, "--epochs", "1") == 0
    from transformers import AutoModelForImageClassification

    assert AutoModelForImageClassification.from_pretrained(out).config.id2label == {0: "real", 1: "ai"}


def test_push_to_hub_uploads_the_origin_card(tiny_siglip, origin_data, tmp_path, monkeypatch):
    uploads = []
    monkeypatch.setenv("HF_TOKEN", "test-token")
    monkeypatch.setattr(train, "push_to_hub", lambda repo, out, card, message="": uploads.append((repo, card, message))
                        or f"https://huggingface.co/{repo}")
    out = tmp_path / "out"
    assert train_origin(tiny_siglip, origin_data, out, "--fast", "--epochs", "1",
                        "--push-to-hub", "--repo", "someone/vigora-photo-origin") == 0
    [(repo, card, message)] = uploads
    assert repo == "someone/vigora-photo-origin"
    assert "origin" in message
    for part in (
        "open datasets", "real camera photos", "AI-generated", "does NOT detect photos downloaded from the internet",
        "only as a hint for the 112 operator", "never rejects a report", "cc-by-4.0", "COCO photos come from Flickr",
        "`susy_dalle3`", "НЕ разпознава снимки, свалени от интернет", "Никога не отхвърля сигнал",
        "отворени набори от данни", "HPAI-BSC/SuSy-Dataset",
    ):
        assert part in card, part


# --------------------------------------------------------------- pieces


def test_messaging_app_recompression(monkeypatch):
    big = Image.new("RGB", (2000, 1500), (120, 80, 40))
    out = evaluate.messaging_app(big)
    assert out.size == (1280, 960) and out.mode == "RGB"
    assert evaluate.messaging_app(Image.new("RGB", (640, 480))).size == (640, 480)  # never enlarged, like the apps

    # It is saved as JPEG with quality 70 (the loss is that of quality 70).
    saved = []
    real_save = Image.Image.save
    monkeypatch.setattr(Image.Image, "save", lambda self, fp, fmt=None, **kw: saved.append((fmt, kw)) or
                        real_save(self, fp, fmt, **kw))
    textured = photo("real", 7)
    again = evaluate.messaging_app(textured)
    assert saved == [("JPEG", {"quality": 70})]
    assert again.size == textured.size and again.tobytes() != textured.tobytes()


def test_source_of_test_photos():
    assert evaluate.source_of(Path("test/ai/susy_dalle3_photo_12_abc.jpg")) == "susy_dalle3"
    assert evaluate.source_of(Path("test/real/julienlucas_real_0a1b2c.jpg")) == "julienlucas_real"
    assert evaluate.source_of(Path("test/real/my_phone_photo_1a2b.jpg")) == "own"


def test_compare_base_is_only_for_origin(tmp_path):
    (tmp_path / "test").mkdir()
    with pytest.raises(SystemExit):
        evaluate.parse_args(["--data", str(tmp_path), "--compare-base"])
    args = evaluate.parse_args(["--task", "origin", "--data", str(tmp_path), "--compare-base"])
    assert args.base == "Ateeqq/ai-vs-human-image-detector"
