"""Fine-tune an image classifier on ml/data.

Reads the image folder made by build_dataset.py (train / val / test), trains a
Hugging Face model (default google/vit-base-patch16-224-in21k) on the classes in
classes.py, evaluates the best epoch on the test split and saves to ml/outputs/:

    config.json, model.safetensors, preprocessor_config.json   the model
    metrics.json            test accuracy, macro F1, per-class scores
    confusion_matrix.png    test confusion matrix (Bulgarian class names)
    training_curve.png      training loss and validation accuracy per epoch

Three ways to train (run `python ml/check_pc.py` to see which suits this PC):

    (default)          full fine-tuning with the transformers Trainer. Best
                       results; needs an NVIDIA GPU to finish in minutes.
    --freeze-backbone  the base model is frozen and only the classification
                       layer learns, still with augmentation. Faster than full
                       training, slower than --fast.
    --fast             for computers without a GPU. The base model is frozen;
                       the image features of train / val / test are computed
                       once (cached in ml/outputs/features/ and reused while the
                       data and the model stay the same), then the classification
                       layer is trained on them for --epochs (default 20) with
                       early stopping on validation F1.

All three save the same files, so evaluate.py and --push-to-hub work the same.
Ctrl+C stops cleanly: the first press stops after the current step (the last
saved checkpoint is kept), a second press stops at once.

With --push-to-hub --repo <user>/<name> the model, the files above and a model
card (English and Bulgarian) are uploaded to Hugging Face. The token is read
from the HF_TOKEN environment variable.

Usage:
    python ml/train.py [--task incident | origin]
                       [--fast | --freeze-backbone] [--epochs N] [--lr LR]
                       [--batch-size 32] [--patience 5]
                       [--model google/vit-base-patch16-224-in21k]
                       [--data ml/data] [--out ml/outputs]
                       [--push-to-hub --repo SHIAli23/vigora-photo-classifier]

--task origin trains the second model (real camera photo / AI-generated,
origin_classes.py) from Ateeqq/ai-vs-human-image-detector on ml/data_origin into
ml/outputs_origin, with augmentation that keeps the pixels intact (see
make_transforms). The base already has a two-class head with its own labels
("ai" / "hum"); it is replaced by a new head with ours (see load_base_model), and
--push-to-hub --repo <user>/vigora-photo-origin uploads it with its own model card
(origin_card.py).
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import os
import platform
import shutil
import signal
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from classes import CLASSES, CONFIRMS_INCIDENT, ID2LABEL, LABEL2ID, LABELS_BG
from tasks import add_task_argument, task_settings

# Windows without developer mode cannot make symlinks in the Hugging Face cache;
# it still works (files are copied), so skip the long warning about it.
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

SEED = 42
SPLITS = {"train": "train", "validation": "val", "test": "test"}  # dataset split -> folder
FEATURES_VERSION = 1  # bump when the way features are computed changes
# Model files written by every mode; anything else in the output folder is a report.
MODEL_FILES = ("config.json", "model.safetensors", "preprocessor_config.json")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Train the photo classifier.")
    add_task_argument(parser)
    parser.add_argument(
        "--model",
        help=f"base model (default {task_settings('incident').model_name}; "
        f"{task_settings('origin').model_name} with --task origin)",
    )
    parser.add_argument(
        "--data", type=Path, help="image folder from build_dataset.py (default ml/data; ml/data_origin with --task origin)"
    )
    parser.add_argument(
        "--out", type=Path, help="output folder (default ml/outputs; ml/outputs_origin with --task origin)"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--fast",
        action="store_true",
        help="for computers without a GPU: freeze the base model, compute the image features once "
        "(cached) and train only the classification layer",
    )
    mode.add_argument(
        "--freeze-backbone",
        action="store_true",
        help="freeze the base model and train only the classification layer, with augmentation",
    )
    parser.add_argument("--epochs", type=float, default=None, help="training epochs (default 4; 20 with --fast)")
    parser.add_argument(
        "--lr", type=float, default=None, help="learning rate (default 5e-5; 1e-3 with --fast / --freeze-backbone)"
    )
    parser.add_argument("--batch-size", type=int, default=None, help="default 32 on a GPU or with --fast, else 16")
    parser.add_argument(
        "--patience", type=int, default=5, help="--fast: stop after this many epochs without a better val F1"
    )
    parser.add_argument("--push-to-hub", action="store_true", help="upload the model to Hugging Face")
    parser.add_argument("--repo", help="Hugging Face repo for --push-to-hub, e.g. SHIAli23/vigora-photo-classifier")
    args = parser.parse_args(argv)

    task = task_settings(args.task)
    args.model = args.model or task.model_name
    args.data = args.data or task.data_dir
    args.out = args.out or task.out_dir
    args.mode = "fast" if args.fast else "freeze-backbone" if args.freeze_backbone else "full"
    if args.epochs is None:
        args.epochs = 20 if args.fast else 4
    if args.lr is None:
        args.lr = 5e-5 if args.mode == "full" else 1e-3
    if args.epochs <= 0:
        parser.error("--epochs must be above 0")
    if args.patience < 1:
        parser.error("--patience must be at least 1")

    if args.push_to_hub:
        if not args.repo or "/" not in args.repo:
            example = "vigora-photo-origin" if args.task == "origin" else "vigora-photo-classifier"
            parser.error(f"--push-to-hub needs --repo <user>/<name>, e.g. SHIAli23/{example}")
        if not os.environ.get("HF_TOKEN"):
            parser.error(
                "--push-to-hub needs a Hugging Face token with write access in the HF_TOKEN environment "
                "variable (PowerShell: $env:HF_TOKEN = \"...\")"
            )
    for folder in SPLITS.values():
        if not (args.data / folder).is_dir():
            parser.error(f"{args.data / folder} not found - run build_dataset.py first")
    return args


# ------------------------------------------------------------------- data


def use_task(task: str) -> None:
    """Point the class names used in this module at the classes of the task."""
    global CLASSES, ID2LABEL, LABEL2ID, LABELS_BG
    cls = task_settings(task).classes
    CLASSES, ID2LABEL, LABEL2ID, LABELS_BG = cls.CLASSES, cls.ID2LABEL, cls.LABEL2ID, cls.LABELS_BG


def load_data(data_dir: Path):
    from datasets import load_dataset

    ds = load_dataset("imagefolder", data_dir=str(data_dir))
    # imagefolder numbers the folders alphabetically; use the order from classes.py.
    ds = ds.align_labels_with_mapping(LABEL2ID, "label")
    names = ds["train"].features["label"].names
    if names != CLASSES:
        raise SystemExit(f"Unexpected classes in {data_dir}: {names} (expected {CLASSES})")
    return ds


class RandomSquareCrop:
    """A random square crop of the full-size photo, its side at least min_fraction of the shorter side.

    Cropping before any resize keeps the pixels as they are, and a square crop
    keeps the proportions when it is resized to the model's square input.
    """

    def __init__(self, min_fraction: float = 0.9):
        self.min_fraction = min_fraction

    def __call__(self, img):
        import random

        w, h = img.size
        side = max(1, round(min(w, h) * random.uniform(self.min_fraction, 1.0)))
        left = random.randint(0, w - side)
        top = random.randint(0, h - side)
        return img.crop((left, top, left + side, top + side))


def center_square_crop(img):
    """The largest square in the middle of the full-size photo."""
    w, h = img.size
    side = min(w, h)
    left, top = (w - side) // 2, (h - side) // 2
    return img.crop((left, top, left + side, top + side))


def make_transforms(processor, task: str = "incident"):
    """(train, eval) functions that turn a batch of PIL images into pixel_values.

    incident: the usual augmentation (random resized crop, flip, color jitter).
    origin: nothing that hides the traces a camera or a generator leaves in the
    pixels - a crop of (almost) the whole photo is taken at full size and only
    then resized, with a horizontal flip and no color changes; eval uses the
    center square.
    """
    from torchvision import transforms as T

    size = processor.size
    height = size.get("height") or size.get("shortest_edge") or 224
    width = size.get("width") or height
    normalize = T.Normalize(mean=processor.image_mean, std=processor.image_std)

    if task == "origin":
        train_tf = T.Compose(
            [
                RandomSquareCrop(0.9),
                T.Resize((height, width)),
                T.RandomHorizontalFlip(),
                T.ToTensor(),
                normalize,
            ]
        )
        eval_tf = T.Compose(
            [
                T.Lambda(center_square_crop),
                T.Resize((height, width)),
                T.ToTensor(),
                normalize,
            ]
        )
    else:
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


# ------------------------------------------------------------ model parts


def classification_head(model):
    """The last layer that turns image features into class scores."""
    head = getattr(model, "classifier", None)
    if head is None:
        raise SystemExit(f"{type(model).__name__} has no 'classifier' layer; use full training for this model.")
    return head


def freeze_base(model) -> int:
    """Freeze everything except the classification head; return the trainable parameter count."""
    for p in model.parameters():
        p.requires_grad = False
    for p in classification_head(model).parameters():
        p.requires_grad = True
    return sum(p.numel() for p in model.parameters() if p.requires_grad)


def load_base_model(model_id: str):
    """The base model with a classification head for our classes.

    A head of another size is replaced by ignore_mismatched_sizes. A head of the
    same size but with other labels (the SigLIP base of --task origin has "ai" /
    "hum", we have "real" / "ai") would be kept as it is, its outputs meaning
    other classes, so it is replaced by a new one too.
    """
    from transformers import AutoConfig, AutoModelForImageClassification

    id2label = AutoConfig.from_pretrained(model_id).id2label
    base_labels = [id2label[i] for i in sorted(id2label)]
    model = AutoModelForImageClassification.from_pretrained(
        model_id,
        num_labels=len(CLASSES),
        id2label=ID2LABEL,
        label2id=LABEL2ID,
        ignore_mismatched_sizes=True,
    )
    named = not all(name.startswith("LABEL_") for name in base_labels)
    if named and len(base_labels) == len(CLASSES) and base_labels != CLASSES:
        head = classification_head(model)
        head.reset_parameters()
        print(f"New classification head: the base model's head ({' / '.join(base_labels)}) was replaced.")
    return model


def save_model(model, processor, out: Path) -> None:
    """The final model in the Hugging Face format (same files in every mode)."""
    out.mkdir(parents=True, exist_ok=True)
    model.save_pretrained(str(out))
    processor.save_pretrained(str(out))


# --------------------------------------------------------- Ctrl+C handling


class GracefulStop:
    """First Ctrl+C asks the training loop to stop at a safe point; the second stops at once."""

    def __init__(self) -> None:
        self.requested = False
        self._old = None

    def __enter__(self) -> "GracefulStop":
        if threading.current_thread() is threading.main_thread():
            self._old = signal.signal(signal.SIGINT, self._handle)
        return self

    def __exit__(self, *exc) -> None:
        if self._old is not None:
            signal.signal(signal.SIGINT, self._old)

    def _handle(self, signum, frame) -> None:
        if self.requested:
            raise KeyboardInterrupt
        self.requested = True
        print(
            "\n\nCtrl+C: stopping after the current step (press Ctrl+C again to stop at once) ...",
            flush=True,
        )


class Stopped(Exception):
    """Training was stopped with Ctrl+C."""


# --------------------------------------------------------- time estimates


def format_duration(seconds: float) -> str:
    if seconds >= 3600:
        return f"{seconds / 3600:.1f} h"
    if seconds >= 60:
        return f"{round(seconds / 60)} min"
    return f"{max(1, round(seconds))} s"


def time_steps(model, dataset, batch_size: int) -> tuple[float, float]:
    """Seconds for one training step on a batch, and for a forward pass (no gradients) per photo."""
    import torch

    n = min(batch_size, len(dataset))
    batch = collate([dataset[i] for i in range(n)])
    model.train()
    times = []
    for _ in range(2):
        start = time.perf_counter()
        out = model(**batch)
        out.loss.backward()
        times.append(time.perf_counter() - start)
    model.zero_grad(set_to_none=True)
    model.eval()
    with torch.inference_mode():
        start = time.perf_counter()
        model(pixel_values=batch["pixel_values"])
        forward = (time.perf_counter() - start) / n
    return times[-1], forward


def task_flag(args) -> str:
    """The --task option to repeat in the commands this script suggests."""
    return "" if args.task == "incident" else f" --task {args.task}"


def cpu_warning(args, model, train_ds, sizes: dict, batch_size: int, checkpoints: Path) -> str:
    """Warning with a time estimate before training on the CPU."""
    step, per_photo = time_steps(model, train_ds, batch_size)
    steps = int(-(-sizes["train"] // batch_size) * args.epochs)
    # + the validation split after every epoch and the test split at the end
    evals = (math.ceil(args.epochs) * sizes["validation"] + sizes["test"]) * per_photo
    total = step * steps + evals
    fast = per_photo * sum(sizes.values())  # --fast: one forward pass over every photo
    what = "full training" if args.mode == "full" else "training with --freeze-backbone"
    lines = [
        "",
        "!" * 70,
        f"WARNING: no NVIDIA GPU found - {what} runs on the CPU and is slow.",
        f"  Estimated time: about {format_duration(total)} "
        f"({steps} steps: {args.epochs:g} epochs x {-(-sizes['train'] // batch_size)} batches of {batch_size}).",
        "  Faster on this computer:",
        f"    python ml/train.py{task_flag(args)} --fast   about {format_duration(fast)} for the image features (computed once,",
        "                                then reused), plus seconds for training the last layer.",
    ]
    if args.mode == "full":
        lines.append(f"    python ml/train.py{task_flag(args)} --freeze-backbone   only the last layer learns, with augmentation.")
    lines += [
        f"  Ctrl+C stops cleanly; the model after each finished epoch is kept in {checkpoints}",
        "!" * 70,
        "",
    ]
    return "\n".join(lines)


# ------------------------------------------------------------ feature cache


def file_fingerprint(paths, root: Path) -> list:
    """[relative path, size, modified time] of each file."""
    rows = []
    for p in sorted(paths):
        st = p.stat()
        rows.append([p.relative_to(root).as_posix(), st.st_size, st.st_mtime_ns])
    return rows


def data_fingerprint(data_dir: Path) -> str:
    """Changes when any photo in train / val / test is added, removed or changed."""
    files = [p for folder in SPLITS.values() for p in (data_dir / folder).rglob("*") if p.is_file()]
    return hashlib.sha256(json.dumps(file_fingerprint(files, data_dir)).encode()).hexdigest()


def model_fingerprint(model_id: str, model, processor) -> str:
    """Changes when the base model or the image preparation changes."""
    parts = {
        "model": str(model_id),
        "revision": getattr(model.config, "_commit_hash", None),
        "processor": processor.to_dict(),
    }
    local = Path(model_id)
    if local.is_dir():
        parts["files"] = file_fingerprint((p for p in local.iterdir() if p.is_file()), local)
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()


def cache_key(data_fp: str, model_fp: str) -> str:
    return hashlib.sha256(f"v{FEATURES_VERSION}|{data_fp}|{model_fp}".encode()).hexdigest()


def read_cache(path: Path, key: str) -> dict | None:
    """The cached features of one split, or None if missing, broken or made from other data / model."""
    import torch

    if not path.exists():
        return None
    try:
        cached = torch.load(path, map_location="cpu", weights_only=True)
    except Exception:  # noqa: BLE001 - a broken cache file is simply recomputed
        return None
    return cached if cached.get("key") == key else None


def load_or_compute_features(cache_dir: Path, split: str, key: str, compute):
    """Features + labels of one split from the cache, or computed with compute() and cached.

    Returns (features, labels, reused).
    """
    import torch

    path = cache_dir / f"{split}.pt"
    cached = read_cache(path, key)
    if cached is not None:
        return cached["features"], cached["labels"], True
    features, labels = compute()
    cache_dir.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    torch.save({"key": key, "features": features, "labels": labels}, tmp)
    os.replace(tmp, path)  # never leave a half-written cache file
    return features, labels, False


def extract_features(model, dataset, batch_size: int, device: str, name: str, stop: GracefulStop, progress: dict):
    """Run the frozen model once over a split and keep what goes into the classification layer.

    progress = {"done": photos done in earlier splits, "total": photos in all splits still to do,
    "started": time.time() of the first split} for the overall time estimate.
    """
    import torch

    captured = []
    handle = classification_head(model).register_forward_pre_hook(
        lambda module, inputs: captured.append(inputs[0].detach().float().cpu())
    )
    labels: list[int] = []
    n = len(dataset)
    model.eval()
    try:
        with torch.inference_mode():
            for start in range(0, n, batch_size):
                batch = dataset[start : start + batch_size]
                model(pixel_values=torch.stack(batch["pixel_values"]).to(device))
                labels.extend(batch["label"])
                done = start + len(batch["label"])
                progress["done"] += len(batch["label"])
                elapsed = time.time() - progress["started"]
                left = elapsed / progress["done"] * (progress["total"] - progress["done"])
                print(
                    f"\r  {name}: {done}/{n} photos ({done * 100 // n}%) | "
                    f"{format_duration(elapsed)} so far, about {format_duration(left)} left   ",
                    end="",
                    flush=True,
                )
                if stop.requested:
                    print()
                    raise Stopped
    finally:
        handle.remove()
    print()
    return torch.cat(captured), torch.tensor(labels)


def train_head(model, feats: dict, epochs: int, lr: float, batch_size: int, patience: int, device: str, stop):
    """Train the classification layer on cached features; keep the epoch with the best val F1.

    Returns a log history in the same format as the transformers Trainer.
    """
    import torch
    from torch import nn

    head = classification_head(model).to(device)
    x_train, y_train = feats["train"]
    x_val, y_val = feats["validation"]
    optimizer = torch.optim.AdamW(head.parameters(), lr=lr, weight_decay=0.01)
    loss_fn = nn.CrossEntropyLoss()
    gen = torch.Generator().manual_seed(SEED)

    history: list[dict] = []
    best_f1, best_state, since_best = -1.0, None, 0
    for epoch in range(1, epochs + 1):
        head.train()
        total = 0.0
        for idx in torch.randperm(len(y_train), generator=gen).split(batch_size):
            loss = loss_fn(head(x_train[idx].to(device)), y_train[idx].to(device))
            optimizer.zero_grad()
            loss.backward()
            optimizer.step()
            total += loss.item() * len(idx)
        head.eval()
        with torch.no_grad():
            logits = head(x_val.to(device)).float().cpu()
        val_loss = loss_fn(logits, y_val).item()
        m = compute_metrics((logits.numpy(), y_val.numpy()))
        history.append({"epoch": float(epoch), "loss": total / len(y_train)})
        history.append(
            {"epoch": float(epoch), "eval_loss": val_loss, "eval_accuracy": m["accuracy"], "eval_f1": m["f1"]}
        )
        better = m["f1"] > best_f1
        print(
            f"  epoch {epoch:>2}/{epochs}: loss {total / len(y_train):.4f} | "
            f"val accuracy {m['accuracy']:.3f}  F1 {m['f1']:.3f}{'  *best' if better else ''}"
        )
        if better:
            best_f1, best_state, since_best = m["f1"], copy.deepcopy(head.state_dict()), 0
        else:
            since_best += 1
            if since_best >= patience:
                print(f"  No better validation F1 for {patience} epochs - stopping early.")
                break
        if stop.requested:
            raise Stopped
    head.load_state_dict(best_state)
    return history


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


# How each mode is described in the model card (English, Bulgarian).
MODE_TEXT = {
    "full": ("with the transformers Trainer", "с transformers Trainer"),
    "freeze-backbone": (
        "with the transformers Trainer, training only the classification layer (the ViT base frozen)",
        "с transformers Trainer, като е обучаван само класификационният слой (основата на ViT е замразена)",
    ),
    "fast": (
        "by training only the classification layer on image features computed once with the frozen ViT base",
        "като е обучаван само класификационният слой върху признаци на снимките, изчислени веднъж "
        "със замразената основа на ViT",
    ),
}


def build_model_card(repo: str, metrics: dict, data_dir: Path) -> str:
    """Model card text (English + Bulgarian) for the Hugging Face repo."""
    sources_path = data_dir / "sources.json"
    sources = json.loads(sources_path.read_text(encoding="utf-8")) if sources_path.exists() else []
    used_sources = [s for s in sources if s.get("images_used")]
    hub_datasets = [s["name"] for s in used_sources if s["link"].startswith("https://huggingface.co/datasets/")]

    test = metrics["test"]
    per_class = test["per_class"]
    counts = metrics["dataset"]
    training = metrics["training"]
    how_en, how_bg = MODE_TEXT[training.get("mode", "full")]
    epochs = training.get("epochs_run", training["epochs"])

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
{how_en}: {epochs:g} epochs, learning rate
{training['learning_rate']:g}, batch size {training['batch_size']},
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
{how_bg}: {epochs:g} епохи, скорост на обучение
{training['learning_rate']:g}, размер на партидата {training['batch_size']};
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


def push_to_hub(repo: str, out: Path, card: str, message: str = "Upload Vigora photo classifier") -> str:
    from huggingface_hub import HfApi

    api = HfApi(token=os.environ["HF_TOKEN"])
    api.create_repo(repo, repo_type="model", exist_ok=True)
    api.upload_folder(
        repo_id=repo,
        folder_path=str(out),
        ignore_patterns=["checkpoints/**", "features/**", "runs/**", "*.lock", "training_args.bin"],
        commit_message=message,
    )
    api.upload_file(
        path_or_fileobj=card.encode("utf-8"),
        path_in_repo="README.md",
        repo_id=repo,
        commit_message="Update model card",
    )
    return f"https://huggingface.co/{repo}"


# ------------------------------------------------------------ training modes


def run_trainer(args, model, processor, ds, sizes, batch_size: int, gpu: bool, stop: GracefulStop):
    """Full fine-tuning or --freeze-backbone with the transformers Trainer.

    Returns (test logits, test labels, log history, epochs run).
    """
    from transformers import Trainer, TrainerCallback, TrainingArguments

    class StopOnCtrlC(TrainerCallback):
        def on_step_end(self, targs, state, control, **kwargs):
            if stop.requested:
                control.should_training_stop = True
            return control

    train_tf, eval_tf = make_transforms(processor, args.task)
    train_ds = ds["train"].with_transform(train_tf)
    val_ds = ds["validation"].with_transform(eval_tf)
    test_ds = ds["test"].with_transform(eval_tf)

    checkpoints = args.out / "checkpoints"
    if checkpoints.exists():
        print(f"Removing checkpoints of an earlier run in {checkpoints}")
        shutil.rmtree(checkpoints, ignore_errors=True)
    if not gpu:
        print(cpu_warning(args, model, train_ds, sizes, batch_size, checkpoints))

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
        # Worker processes on Windows re-import this script and make Ctrl+C hang; load in the main process.
        dataloader_num_workers=0 if platform.system() == "Windows" else 2,
        dataloader_pin_memory=gpu,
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
        callbacks=[StopOnCtrlC()],
    )
    trainer.train()
    if stop.requested:
        raise Stopped
    if not any("eval_f1" in h for h in trainer.state.log_history):
        raise SystemExit("Training ended before the first validation - try more --epochs.")

    print("\nEvaluating the best model on the test split ...")
    prediction = trainer.predict(test_ds)
    shutil.rmtree(checkpoints, ignore_errors=True)
    return prediction.predictions, prediction.label_ids, trainer.state.log_history, trainer.state.epoch


def run_fast(args, model, processor, ds, sizes, batch_size: int, device: str, stop: GracefulStop):
    """--fast: cached features from the frozen base, then train the classification layer.

    Returns (test logits, test labels, log history, epochs run, minutes spent on features).
    """
    import torch

    _, eval_tf = make_transforms(processor, args.task)
    cache_dir = args.out / "features"
    key = cache_key(data_fingerprint(args.data), model_fingerprint(args.model, model, processor))
    model.to(device)

    to_do = [split for split in SPLITS if read_cache(cache_dir / f"{split}.pt", key) is None]
    if to_do:
        photos = sum(sizes[s] for s in to_do)
        print(
            f"\nComputing image features once for {photos} photos ({', '.join(to_do)}) on {device.upper()}; "
            f"they are cached in {cache_dir} and reused while the data and the model stay the same."
        )
    else:
        print(f"\nReusing the cached image features in {cache_dir} (data and model unchanged).")

    progress = {"done": 0, "total": sum(sizes[s] for s in to_do), "started": time.time()}
    feats = {}
    for split in SPLITS:
        def compute(split=split):
            return extract_features(
                model, ds[split].with_transform(eval_tf), batch_size, device, split, stop, progress
            )

        x, y, reused = load_or_compute_features(cache_dir, split, key, compute)
        feats[split] = (x, y)
        if reused and to_do:
            print(f"  {split}: reused {len(y)} cached features")
    feature_minutes = (time.time() - progress["started"]) / 60 if to_do else 0.0

    print(f"\nTraining the classification layer for up to {int(args.epochs)} epochs (early stopping: {args.patience}):")
    history = train_head(model, feats, int(args.epochs), args.lr, batch_size, args.patience, device, stop)
    epochs_run = max(h["epoch"] for h in history)

    head = classification_head(model)
    with torch.no_grad():
        logits = head(feats["test"][0].to(device)).float().cpu().numpy()
    return logits, feats["test"][1].numpy(), history, epochs_run, feature_minutes


# ------------------------------------------------------------------- main


def write_outputs(args, model, processor, logits, labels, log_history, info: dict) -> dict:
    """Save the model, metrics.json, confusion_matrix.png and training_curve.png."""
    import numpy as np
    from sklearn.metrics import classification_report, confusion_matrix

    preds = np.argmax(logits, axis=-1)
    ids = list(range(len(CLASSES)))
    report = classification_report(labels, preds, labels=ids, target_names=CLASSES, output_dict=True, zero_division=0)
    matrix = confusion_matrix(labels, preds, labels=ids)
    best_val = max((h for h in log_history if "eval_f1" in h), key=lambda h: h["eval_f1"])

    save_model(model, processor, args.out)
    metrics = {
        "base_model": args.model,
        "classes": CLASSES,
        "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "device": info["device"],
        "training": info["training"],
        "dataset": info["dataset"],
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
    save_training_curve(log_history, args.out / "training_curve.png")
    return metrics


def print_stopped(args) -> None:
    from transformers.trainer_utils import get_last_checkpoint

    out = args.out.resolve()
    print("\n" + "=" * 60)
    print("Training stopped (Ctrl+C). The model in", out, "was not replaced.")
    if args.mode == "fast":
        cache = out / "features"
        done = sorted(p.stem for p in cache.glob("*.pt")) if cache.is_dir() else []
        if done:
            print(f"Image features kept in {cache} ({', '.join(done)}); the next --fast run reuses them.")
        else:
            print("No image features were finished yet.")
    else:
        checkpoints = out / "checkpoints"
        last = get_last_checkpoint(str(checkpoints)) if checkpoints.is_dir() else None
        if last:
            print(f"Last saved checkpoint (model after the last finished epoch): {last}")
            print(f"  check it with: python ml/evaluate.py{task_flag(args)} --model \"{last}\"")
        else:
            print("No checkpoint was saved yet (one is saved at the end of every epoch).")
    print("=" * 60)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    use_task(args.task)

    import torch
    from transformers import AutoImageProcessor, set_seed

    gpu = torch.cuda.is_available()
    device = "cuda" if gpu else "cpu"
    device_name = torch.cuda.get_device_name(0) if gpu else "CPU"
    batch_size = args.batch_size or (32 if gpu or args.mode == "fast" else 16)
    print(
        f"Device: {device_name} | mode: {args.mode} | model: {args.model} | epochs: {args.epochs:g} | "
        f"lr: {args.lr:g} | batch: {batch_size} | task: {args.task}"
    )

    ds = load_data(args.data)
    sizes = {split: len(ds[split]) for split in SPLITS}
    print(f"Data from {args.data}: " + ", ".join(f"{k} {v}" for k, v in sizes.items()))

    set_seed(SEED)
    processor = AutoImageProcessor.from_pretrained(args.model)
    model = load_base_model(args.model)
    if args.mode != "full":
        trainable = freeze_base(model)
        total = sum(p.numel() for p in model.parameters())
        print(f"Base model frozen: training {trainable:,} of {total:,} parameters (the classification layer).")

    started = time.time()
    feature_minutes = None
    try:
        with GracefulStop() as stop:
            if args.mode == "fast":
                logits, labels, history, epochs_run, feature_minutes = run_fast(
                    args, model, processor, ds, sizes, batch_size, device, stop
                )
            else:
                logits, labels, history, epochs_run = run_trainer(
                    args, model, processor, ds, sizes, batch_size, gpu, stop
                )
    except (Stopped, KeyboardInterrupt):
        print_stopped(args)
        return 130
    train_minutes = (time.time() - started) / 60

    training = {
        "mode": args.mode,
        "epochs": args.epochs,
        "epochs_run": epochs_run,
        "learning_rate": args.lr,
        "batch_size": batch_size,
        "fp16": gpu and args.mode != "fast",
        "seed": SEED,
        "minutes": round(train_minutes, 1),
    }
    if feature_minutes is not None:
        training["feature_minutes"] = round(feature_minutes, 1)
        training["patience"] = args.patience
    info = {
        "device": device_name,
        "training": training,
        "dataset": {"train": sizes["train"], "validation": sizes["validation"], "test": sizes["test"]},
    }
    model.to("cpu")
    metrics = write_outputs(args, model, processor, logits, labels, history, info)

    link = None
    if args.push_to_hub:
        print(f"\nUploading to Hugging Face ({args.repo}) ...")
        if args.task == "origin":
            from origin_card import build_origin_model_card

            card = build_origin_model_card(args.repo, metrics, args.data)
            link = push_to_hub(args.repo, args.out, card, "Upload Vigora photo origin model")
        else:
            card = build_model_card(args.repo, metrics, args.data)
            link = push_to_hub(args.repo, args.out, card)

    test = metrics["test"]
    best = metrics["best_validation"]
    out = args.out.resolve()
    print("\n" + "=" * 60)
    print(f"Test accuracy: {test['accuracy']:.3f}   macro F1: {test['f1']:.3f}   ({sizes['test']} images)")
    for c in CLASSES:
        p = test["per_class"][c]
        print(f"  {c:<9} ({LABELS_BG[c]}): precision {p['precision']:.3f}  recall {p['recall']:.3f}")
    print(f"Best validation epoch: {best['epoch']:g} (F1 {best['f1']:.3f}), training took {train_minutes:.1f} min")
    print(f"Saved to {out}:")
    print(f"  model:   {', '.join(MODEL_FILES)}")
    print("  reports: metrics.json, confusion_matrix.png, training_curve.png")
    if args.mode == "fast":
        print(f"  cached image features: {out / 'features'}")
    print(f"Next: python ml/evaluate.py{task_flag(args)} --model \"{out}\"")
    print(f"Model: {link}" if link else "Model: not uploaded (add --push-to-hub --repo <user>/<name>)")
    print("=" * 60)
    return 0


if __name__ == "__main__":
    sys.exit(main())
