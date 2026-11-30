"""Fine-tune an image classifier on ml/data with the transformers Trainer.

Reads the image folder made by build_dataset.py (train / val / test), fine-tunes
a Hugging Face model (default google/vit-base-patch16-224-in21k) on the classes
in classes.py, evaluates the best checkpoint on the test split and saves to
ml/outputs/:

    config.json, model.safetensors, preprocessor_config.json   the model
    metrics.json            test accuracy, macro F1, per-class scores
    confusion_matrix.png    test confusion matrix (Bulgarian class names)
    training_curve.png      training loss and validation accuracy per epoch

With --push-to-hub --repo <user>/<name> the model, the files above and a model
card (English and Bulgarian) are uploaded to Hugging Face. The token is read
from the HF_TOKEN environment variable.

Usage:
    python ml/train.py [--epochs 4] [--lr 5e-5] [--batch-size 32]
                       [--model google/vit-base-patch16-224-in21k]
                       [--data ml/data] [--out ml/outputs]
                       [--push-to-hub --repo SHIAli23/vigora-photo-classifier]
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from classes import CLASSES, CONFIRMS_INCIDENT, ID2LABEL, LABEL2ID, LABELS_BG, MODEL_NAME

ML_DIR = Path(__file__).resolve().parent
DEFAULT_DATA = ML_DIR / "data"
DEFAULT_OUT = ML_DIR / "outputs"
SEED = 42


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Fine-tune the photo classifier.")
    parser.add_argument("--model", default=MODEL_NAME, help=f"base model (default {MODEL_NAME})")
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA, help="image folder from build_dataset.py")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="output folder (default ml/outputs)")
    parser.add_argument("--epochs", type=float, default=4, help="training epochs (default 4)")
    parser.add_argument("--lr", type=float, default=5e-5, help="learning rate (default 5e-5)")
    parser.add_argument("--batch-size", type=int, default=None, help="default 32 on a GPU, 16 without")
    parser.add_argument("--push-to-hub", action="store_true", help="upload the model to Hugging Face")
    parser.add_argument("--repo", help="Hugging Face repo for --push-to-hub, e.g. SHIAli23/vigora-photo-classifier")
    args = parser.parse_args(argv)

    if args.push_to_hub:
        if not args.repo or "/" not in args.repo:
            parser.error("--push-to-hub needs --repo <user>/<name>, e.g. SHIAli23/vigora-photo-classifier")
        if not os.environ.get("HF_TOKEN"):
            parser.error(
                "--push-to-hub needs a Hugging Face token with write access in the HF_TOKEN environment "
                "variable (PowerShell: $env:HF_TOKEN = \"...\"; Colab: os.environ['HF_TOKEN'] = "
                "userdata.get('HF_TOKEN'))"
            )
    for split in ("train", "val", "test"):
        if not (args.data / split).is_dir():
            parser.error(f"{args.data / split} not found - run build_dataset.py first")
    return args


# ------------------------------------------------------------------- data


def load_data(data_dir: Path):
    from datasets import load_dataset

    ds = load_dataset("imagefolder", data_dir=str(data_dir))
    # imagefolder numbers the folders alphabetically; use the order from classes.py.
    ds = ds.align_labels_with_mapping(LABEL2ID, "label")
    names = ds["train"].features["label"].names
    if names != CLASSES:
        raise SystemExit(f"Unexpected classes in {data_dir}: {names} (expected {CLASSES})")
    return ds


def make_transforms(processor):
    from torchvision import transforms as T

    size = processor.size
    height = size.get("height") or size.get("shortest_edge") or 224
    width = size.get("width") or height
    normalize = T.Normalize(mean=processor.image_mean, std=processor.image_std)

    train_tf = T.Compose(
        [
            T.RandomResizedCrop((height, width), scale=(0.6, 1.0)),
            T.RandomHorizontalFlip(),
            T.ColorJitter(brightness=0.2, contrast=0.2, saturation=0.2, hue=0.02),
            T.ToTensor(),
            normalize,
        ]
    )
    eval_tf = T.Compose(
        [
            T.Resize(int(height / 0.875)),
            T.CenterCrop((height, width)),
            T.ToTensor(),
            normalize,
        ]
    )

    def apply(tf):
        def run(batch):
            batch["pixel_values"] = [tf(img.convert("RGB")) for img in batch["image"]]
            del batch["image"]
            return batch

        return run

    return apply(train_tf), apply(eval_tf)


def collate(examples):
    import torch

    return {
        "pixel_values": torch.stack([e["pixel_values"] for e in examples]),
        "labels": torch.tensor([e["label"] for e in examples]),
    }


def compute_metrics(eval_pred):
    import numpy as np
    from sklearn.metrics import accuracy_score, f1_score

    logits, labels = eval_pred
    preds = np.argmax(logits, axis=-1)
    return {
        "accuracy": accuracy_score(labels, preds),
        "f1": f1_score(labels, preds, average="macro"),
    }


def estimate_cpu_time(model, dataset, batch_size: int, total_steps: int) -> float:
    """Time two training steps on the CPU and scale up (seconds)."""
    batch = collate([dataset[i] for i in range(min(batch_size, len(dataset)))])
    model.train()
    times = []
    for _ in range(2):
        start = time.perf_counter()
        out = model(**batch)
        out.loss.backward()
        times.append(time.perf_counter() - start)
    model.zero_grad(set_to_none=True)
    return times[-1] * total_steps * 1.15  # + evaluation


# ---------------------------------------------------------------- reports


def save_confusion_matrix(matrix, path: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from sklearn.metrics import ConfusionMatrixDisplay

    labels = [LABELS_BG[c] for c in CLASSES]
    fig, ax = plt.subplots(figsize=(6.5, 5.5), dpi=150)
    ConfusionMatrixDisplay(matrix, display_labels=labels).plot(ax=ax, cmap="Blues", colorbar=False, values_format="d")
    ax.set_title("Матрица на грешките (тестови снимки)", fontsize=13, pad=12)
    ax.set_xlabel("Предсказание на модела", fontsize=11)
    ax.set_ylabel("Истински клас", fontsize=11)
    ax.tick_params(axis="both", labelsize=11)
    for text in ax.texts:
        text.set_fontsize(13)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def save_training_curve(log_history: list[dict], path: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    train = [(h["epoch"], h["loss"]) for h in log_history if "loss" in h and "eval_loss" not in h]
    val = [(h["epoch"], h["eval_accuracy"]) for h in log_history if "eval_accuracy" in h]

    fig, ax = plt.subplots(figsize=(7, 4.5), dpi=150)
    if train:
        ax.plot(*zip(*train), marker="o", color="tab:red", label="Загуба при обучение")
    ax.set_xlabel("Епоха")
    ax.set_ylabel("Загуба при обучение", color="tab:red")
    ax.grid(alpha=0.3)
    ax2 = ax.twinx()
    if val:
        ax2.plot(*zip(*val), marker="s", color="tab:blue", label="Точност (валидация)")
    ax2.set_ylabel("Точност (валидация)", color="tab:blue")
    ax2.set_ylim(0, 1.02)
    from matplotlib.ticker import MaxNLocator

    ax.xaxis.set_major_locator(MaxNLocator(integer=True))
    lines = ax.get_lines() + ax2.get_lines()
    ax.legend(
        lines,
        [line.get_label() for line in lines],
        loc="upper center",
        bbox_to_anchor=(0.5, -0.15),
        ncol=2,
        frameon=False,
    )
    ax.set_title("Обучение по епохи")
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def build_model_card(repo: str, metrics: dict, data_dir: Path) -> str:
    """Model card text (English + Bulgarian) for the Hugging Face repo."""
    sources_path = data_dir / "sources.json"
    sources = json.loads(sources_path.read_text(encoding="utf-8")) if sources_path.exists() else []
    used_sources = [s for s in sources if s.get("images_used")]
    hub_datasets = [s["name"] for s in used_sources if s["link"].startswith("https://huggingface.co/datasets/")]

    test = metrics["test"]
    per_class = test["per_class"]
    counts = metrics["dataset"]

    def source_rows() -> str:
        rows = []
        for s in used_sources:
            name = f"[{s['name']}]({s['link']})" if s["link"].startswith("http") else s["name"]
            lic = s.get("license") or "unknown / неизвестен"
            if s.get("note"):
                lic += f" ({s['note']})"
            rows.append(f"| {name} | {lic} | {s['images_used']} |")
        return "\n".join(rows) or "| - | - | - |"

    def class_rows(bg: bool) -> str:
        rows = []
        for c in CLASSES:
            p = per_class[c]
            name = LABELS_BG[c] if bg else c
            rows.append(f"| {name} | {p['precision']:.3f} | {p['recall']:.3f} | {p['f1']:.3f} | {p['support']} |")
        return "\n".join(rows)

    def incident(c: str) -> str:
        return f"`{CONFIRMS_INCIDENT[c]}`" if CONFIRMS_INCIDENT[c] else "-"

    yaml_datasets = "".join(f"\n- {d}" for d in hub_datasets)
    return f"""---
library_name: transformers
pipeline_tag: image-classification
base_model: {metrics['base_model']}
license: other
language:
- en
- bg
tags:
- image-classification
- vit
- emergency
datasets:{yaml_datasets}
metrics:
- accuracy
- f1
---

# Vigora photo classifier

Sorts photos attached to emergency reports in Vigora into three classes, so the
112 operator sees at a glance whether the photo matches the reported incident.

| class | Bulgarian | confirms incident type |
|---|---|---|
""" + "\n".join(f"| `{c}` | {LABELS_BG[c]} | {incident(c)} |" for c in CLASSES) + f"""

- `fire`: fire or smoke
- `accident`: a car crash
- `normal`: nothing dangerous

## How it was made

Fine-tuned from [{metrics['base_model']}](https://huggingface.co/{metrics['base_model']}) (ViT)
with the transformers Trainer: {metrics['training']['epochs']:g} epochs, learning rate
{metrics['training']['learning_rate']:g}, batch size {metrics['training']['batch_size']},
the best epoch chosen by validation macro F1.

Images: {counts['train']} train, {counts['validation']} validation, {counts['test']} test,
balanced across the three classes, resized to at most 512 px, with exact and near
duplicates removed so the same photo is never in both train and test.

| dataset | license | images used |
|---|---|---|
{source_rows()}

The training data includes images with an unknown license and images whose terms
allow non-commercial use only, so this model is not licensed for commercial use.

## Test results

Accuracy **{test['accuracy']:.3f}**, macro F1 **{test['f1']:.3f}** on {counts['test']} test images.

| class | precision | recall | F1 | images |
|---|---|---|---|---|
{class_rows(bg=False)}

![Confusion matrix](confusion_matrix.png)

## Limitations

- Trained on a few thousand images; it can be wrong, especially on unusual
  angles, night photos, or scenes unlike the training data.
- Used only as a signal for the 112 operator, never to reject a report.
- Public datasets are mostly web and dashcam images; results on real phone photos
  may be lower.

## Usage

```python
from transformers import pipeline

classifier = pipeline("image-classification", model="{repo}")
classifier("photo.jpg")
```

---

# Vigora: класификатор на снимки

Разпределя снимките към сигналите във Vigora в три класа, за да може операторът
на 112 веднага да види дали снимката отговаря на подадения сигнал.

| клас | значение | потвърждава тип сигнал |
|---|---|---|
""" + "\n".join(f"| `{c}` | {LABELS_BG[c]} | {incident(c)} |" for c in CLASSES) + f"""

- `fire` (пожар): огън или дим
- `accident` (катастрофа): пътнотранспортно произшествие
- `normal` (нищо опасно): няма нищо опасно на снимката

## Как е обучен

Дообучен от [{metrics['base_model']}](https://huggingface.co/{metrics['base_model']}) (ViT)
с transformers Trainer: {metrics['training']['epochs']:g} епохи, скорост на обучение
{metrics['training']['learning_rate']:g}, размер на партидата {metrics['training']['batch_size']};
избрана е най-добрата епоха по macro F1 на валидационните данни.

Снимки: {counts['train']} за обучение, {counts['validation']} за валидация, {counts['test']} за тест,
по равно от трите класа, намалени до най-много 512 px, без еднакви и почти еднакви
снимки, така че една и съща снимка никога не е и в обучението, и в теста.

| набор от данни | лиценз | използвани снимки |
|---|---|---|
{source_rows()}

Част от данните са с неизвестен лиценз или позволяват само некомерсиална употреба,
затова моделът не е лицензиран за комерсиална употреба.

## Резултати от теста

Точност **{test['accuracy']:.3f}**, macro F1 **{test['f1']:.3f}** върху {counts['test']} тестови снимки.

| клас | прецизност | пълнота | F1 | снимки |
|---|---|---|---|---|
{class_rows(bg=True)}

## Ограничения

- Обучен е върху няколко хиляди снимки; може да греши, особено при необичаен
  ъгъл, нощни снимки или сцени, различни от данните за обучение.
- Използва се само като сигнал за оператора на 112 и никога не отхвърля сигнал.
- Публичните набори са главно снимки от интернет и видеорегистратори; върху
  истински снимки от телефон резултатите може да са по-ниски.
"""


def push_to_hub(repo: str, out: Path, card: str) -> str:
    from huggingface_hub import HfApi

    api = HfApi(token=os.environ["HF_TOKEN"])
    api.create_repo(repo, repo_type="model", exist_ok=True)
    api.upload_folder(
        repo_id=repo,
        folder_path=str(out),
        ignore_patterns=["checkpoints/**", "runs/**", "*.lock", "training_args.bin"],
        commit_message="Upload Vigora photo classifier",
    )
    api.upload_file(
        path_or_fileobj=card.encode("utf-8"),
        path_in_repo="README.md",
        repo_id=repo,
        commit_message="Update model card",
    )
    return f"https://huggingface.co/{repo}"


# ------------------------------------------------------------------- main


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    import numpy as np
    import torch
    from sklearn.metrics import classification_report, confusion_matrix
    from transformers import AutoImageProcessor, AutoModelForImageClassification, Trainer, TrainingArguments

    gpu = torch.cuda.is_available()
    batch_size = args.batch_size or (32 if gpu else 16)
    device = torch.cuda.get_device_name(0) if gpu else "CPU"
    print(f"Device: {device} | model: {args.model} | epochs: {args.epochs:g} | lr: {args.lr:g} | batch: {batch_size}")

    ds = load_data(args.data)
    sizes = {split: len(ds[split]) for split in ("train", "validation", "test")}
    print(f"Data from {args.data}: " + ", ".join(f"{k} {v}" for k, v in sizes.items()))

    processor = AutoImageProcessor.from_pretrained(args.model)
    model = AutoModelForImageClassification.from_pretrained(
        args.model,
        num_labels=len(CLASSES),
        id2label=ID2LABEL,
        label2id=LABEL2ID,
        ignore_mismatched_sizes=True,
    )
    train_tf, eval_tf = make_transforms(processor)
    train_ds = ds["train"].with_transform(train_tf)
    val_ds = ds["validation"].with_transform(eval_tf)
    test_ds = ds["test"].with_transform(eval_tf)

    steps_per_epoch = -(-sizes["train"] // batch_size)
    total_steps = int(steps_per_epoch * args.epochs)
    if not gpu:
        seconds = estimate_cpu_time(model, train_ds, batch_size, total_steps)
        estimate = f"{seconds / 3600:.1f} h" if seconds >= 3600 else f"{max(1, round(seconds / 60))} min"
        print(
            f"\nWARNING: no GPU found - training on the CPU. Estimated time: about {estimate} "
            f"for {total_steps} steps.\n"
            "  Use Google Colab with a T4 GPU (Runtime -> Change runtime type) for a run of a few minutes,\n"
            "  or try a quick run with --epochs 1.\n"
        )

    checkpoints = args.out / "checkpoints"
    training_args = TrainingArguments(
        output_dir=str(checkpoints),
        num_train_epochs=args.epochs,
        learning_rate=args.lr,
        per_device_train_batch_size=batch_size,
        per_device_eval_batch_size=batch_size,
        warmup_steps=0.1,  # a float below 1 is a fraction of all steps
        weight_decay=0.01,
        fp16=gpu,
        eval_strategy="epoch",
        save_strategy="epoch",
        logging_strategy="epoch",
        load_best_model_at_end=True,
        metric_for_best_model="f1",
        greater_is_better=True,
        save_total_limit=2,
        save_only_model=True,
        remove_unused_columns=False,
        dataloader_num_workers=0 if platform.system() == "Windows" else 2,
        report_to="none",
        seed=SEED,
    )
    trainer = Trainer(
        model=model,
        args=training_args,
        data_collator=collate,
        train_dataset=train_ds,
        eval_dataset=val_ds,
        processing_class=processor,
        compute_metrics=compute_metrics,
    )

    started = time.time()
    trainer.train()
    train_minutes = (time.time() - started) / 60

    print("\nEvaluating the best model on the test split ...")
    prediction = trainer.predict(test_ds)
    preds = np.argmax(prediction.predictions, axis=-1)
    labels = prediction.label_ids
    report = classification_report(
        labels, preds, labels=list(range(len(CLASSES))), target_names=CLASSES, output_dict=True, zero_division=0
    )
    matrix = confusion_matrix(labels, preds, labels=list(range(len(CLASSES))))
    best_val = max((h for h in trainer.state.log_history if "eval_f1" in h), key=lambda h: h["eval_f1"])

    args.out.mkdir(parents=True, exist_ok=True)
    trainer.save_model(str(args.out))  # model + image processor
    shutil.rmtree(checkpoints, ignore_errors=True)

    metrics = {
        "base_model": args.model,
        "classes": CLASSES,
        "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "device": device,
        "training": {
            "epochs": args.epochs,
            "learning_rate": args.lr,
            "batch_size": batch_size,
            "fp16": gpu,
            "seed": SEED,
            "minutes": round(train_minutes, 1),
        },
        "dataset": {"train": sizes["train"], "validation": sizes["validation"], "test": sizes["test"]},
        "best_validation": {
            "epoch": best_val["epoch"],
            "accuracy": best_val["eval_accuracy"],
            "f1": best_val["eval_f1"],
        },
        "test": {
            "accuracy": report["accuracy"],
            "f1": report["macro avg"]["f1-score"],
            "per_class": {
                c: {
                    "precision": report[c]["precision"],
                    "recall": report[c]["recall"],
                    "f1": report[c]["f1-score"],
                    "support": int(report[c]["support"]),
                }
                for c in CLASSES
            },
            "confusion_matrix": {"labels": CLASSES, "rows_true_cols_predicted": matrix.tolist()},
        },
    }
    (args.out / "metrics.json").write_text(json.dumps(metrics, indent=2, ensure_ascii=False), encoding="utf-8")
    save_confusion_matrix(matrix, args.out / "confusion_matrix.png")
    save_training_curve(trainer.state.log_history, args.out / "training_curve.png")

    link = None
    if args.push_to_hub:
        print(f"\nUploading to Hugging Face ({args.repo}) ...")
        card = build_model_card(args.repo, metrics, args.data)
        link = push_to_hub(args.repo, args.out, card)

    test = metrics["test"]
    print("\n" + "=" * 60)
    print(f"Test accuracy: {test['accuracy']:.3f}   macro F1: {test['f1']:.3f}   ({sizes['test']} images)")
    for c in CLASSES:
        p = test["per_class"][c]
        print(f"  {c:<9} ({LABELS_BG[c]}): precision {p['precision']:.3f}  recall {p['recall']:.3f}")
    print(f"Best validation epoch: {best_val['epoch']:g} (F1 {best_val['eval_f1']:.3f}), "
          f"training took {train_minutes:.1f} min")
    print(f"Saved to {args.out}: model, metrics.json, confusion_matrix.png, training_curve.png")
    print(f"Model: {link}" if link else "Model: not uploaded (add --push-to-hub --repo <user>/<name>)")
    print("=" * 60)
    return 0


if __name__ == "__main__":
    sys.exit(main())
