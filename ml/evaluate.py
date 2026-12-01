"""Evaluate a trained photo classifier and write the results.

Runs the model on the test split (ml/data/test) and/or on any folder of photos,
measures how fast it is on this computer, and saves:

    ml/outputs/results.json         dataset sizes, test accuracy and F1, per-class
                                    metrics, speed, examples it got right/wrong
    ml/outputs/confusion_matrix.png test confusion matrix (Bulgarian class names)

At the end it prints a summary in Bulgarian, ready for the documentation and the
presentation, including the limitations.

Images are prepared exactly as during validation in train.py (resize + center
crop; with --task origin a center square of the full-size photo), so the numbers
match what the model saw while it was being chosen. --task origin evaluates the
second model (real / ai / internet) from ml/outputs_origin on ml/data_origin.

Usage:
    python ml/evaluate.py [--task incident | origin]
                          [--model ml/outputs | sheniz/vigora-photo-classifier]
                          [--data ml/data] [--photos FOLDER] [--out ml/outputs]
                          [--skip-test]
"""

from __future__ import annotations

import argparse
import json
import platform
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from classes import CLASSES, LABELS_BG
from tasks import add_task_argument, task_settings

TASK = "incident"  # set by use_task()
PHOTO_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
BATCH_SIZE = 32
SPEED_PHOTOS = 30  # photos timed one by one, after a short warm-up
N_EXAMPLES = 3


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Evaluate the photo classifier.")
    add_task_argument(parser)
    parser.add_argument(
        "--model", help="local folder or Hugging Face model id (default ml/outputs; ml/outputs_origin with --task origin)"
    )
    parser.add_argument(
        "--data", type=Path, help="dataset folder, uses <data>/test (default ml/data; ml/data_origin with --task origin)"
    )
    parser.add_argument("--photos", type=Path, help="also classify every photo in this folder")
    parser.add_argument(
        "--out", type=Path, help="where results.json goes (default ml/outputs; ml/outputs_origin with --task origin)"
    )
    parser.add_argument("--skip-test", action="store_true", help="don't run on the test split")
    args = parser.parse_args(argv)

    task = task_settings(args.task)
    args.model = args.model or str(task.out_dir)
    args.data = args.data or task.data_dir
    args.out = args.out or task.out_dir

    test_dir = args.data / "test"
    if args.skip_test and not args.photos:
        parser.error("--skip-test needs --photos")
    if not args.skip_test and not test_dir.is_dir():
        if not args.photos:
            parser.error(f"{test_dir} not found - run build_dataset.py first, or use --photos")
        print(f"Note: {test_dir} not found, only classifying --photos.")
        args.skip_test = True
    if args.photos and not args.photos.is_dir():
        parser.error(f"--photos folder not found: {args.photos}")
    return args


# ------------------------------------------------------------- model + data


def use_task(task: str) -> None:
    """Point the class names used in this module at the classes of the task."""
    global TASK, CLASSES, LABELS_BG
    cls = task_settings(task).classes
    TASK, CLASSES, LABELS_BG = task, cls.CLASSES, cls.LABELS_BG


def load_model(model_id: str):
    """Load model + processor; return them with the index map model -> CLASSES."""
    from transformers import AutoImageProcessor, AutoModelForImageClassification

    model = AutoModelForImageClassification.from_pretrained(model_id)
    processor = AutoImageProcessor.from_pretrained(model_id)
    names = [model.config.id2label[i] for i in range(model.config.num_labels)]
    if sorted(names) != sorted(CLASSES):
        raise SystemExit(f"Model classes {names} don't match {CLASSES} of --task {TASK}")
    order = [names.index(c) for c in CLASSES]  # column of each class in the model output
    model.eval()
    return model, processor, order


def list_photos(folder: Path) -> list[Path]:
    return sorted(p for p in folder.rglob("*") if p.is_file() and p.suffix.lower() in PHOTO_SUFFIXES)


def list_test_split(test_dir: Path) -> tuple[list[Path], list[int]]:
    files, labels = [], []
    for idx, label in enumerate(CLASSES):
        for path in list_photos(test_dir / label):
            files.append(path)
            labels.append(idx)
    return files, labels


def make_preprocess(processor, task: str = "incident"):
    """Same resize + center crop + normalisation as validation in train.py for the task."""
    from PIL import Image, ImageOps

    from train import make_transforms

    _, eval_batch = make_transforms(processor, task)

    def preprocess(paths: list[Path]):
        import torch

        images = []
        for path in paths:
            with Image.open(path) as img:
                images.append(ImageOps.exif_transpose(img).convert("RGB"))
        return torch.stack(eval_batch({"image": images})["pixel_values"])

    return preprocess


def predict(model, preprocess, order: list[int], paths: list[Path], device: str):
    """Class probabilities, shape (len(paths), len(CLASSES)), columns in CLASSES order."""
    import numpy as np
    import torch

    model.to(device)
    out = []
    with torch.inference_mode():
        for start in range(0, len(paths), BATCH_SIZE):
            pixels = preprocess(paths[start : start + BATCH_SIZE]).to(device)
            probs = model(pixel_values=pixels).logits.softmax(-1)[:, order]
            out.append(probs.cpu().numpy())
            done = min(start + BATCH_SIZE, len(paths))
            print(f"\r  {done}/{len(paths)} photos", end="", flush=True)
    print()
    return np.concatenate(out) if out else np.zeros((0, len(CLASSES)))


def cpu_name() -> str:
    """Readable processor name, e.g. 'AMD Ryzen 5 3500U' (falls back to the platform string)."""
    try:
        if platform.system() == "Windows":
            import winreg

            key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0")
            return winreg.QueryValueEx(key, "ProcessorNameString")[0].strip()
        if platform.system() == "Linux":
            for line in Path("/proc/cpuinfo").read_text().splitlines():
                if line.startswith("model name"):
                    return line.split(":", 1)[1].strip()
        if platform.system() == "Darwin":
            import subprocess

            return subprocess.run(
                ["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True, check=True
            ).stdout.strip()
    except Exception:  # noqa: BLE001 - only used for display
        pass
    return platform.processor() or platform.machine() or "unknown CPU"


def measure_speed(model, preprocess, paths: list[Path], device: str) -> dict:
    """Milliseconds per photo, one photo at a time as on the server (load + prepare + model)."""
    import torch

    model.to(device)
    sample = paths[:SPEED_PHOTOS]
    with torch.inference_mode():
        for path in sample[:3]:  # warm-up
            model(pixel_values=preprocess([path]).to(device))
        times = []
        for path in sample:
            if device == "cuda":
                torch.cuda.synchronize()
            start = time.perf_counter()
            model(pixel_values=preprocess([path]).to(device)).logits.softmax(-1).cpu()
            if device == "cuda":
                torch.cuda.synchronize()
            times.append((time.perf_counter() - start) * 1000)
    times.sort()
    name = torch.cuda.get_device_name(0) if device == "cuda" else cpu_name()
    return {
        "device": device,
        "name": name,
        "threads": torch.get_num_threads() if device == "cpu" else None,
        "photos": len(times),
        "avg_ms": round(statistics.fmean(times), 1),
        "median_ms": round(statistics.median(times), 1),
        "p95_ms": round(times[min(len(times) - 1, int(len(times) * 0.95))], 1),
    }


# ----------------------------------------------------------------- reports


def score_test_split(labels: list[int], probs, files: list[Path], root: Path) -> dict:
    """Accuracy, macro F1, per-class metrics, confusion matrix and examples."""
    from sklearn.metrics import accuracy_score, classification_report, confusion_matrix, f1_score

    preds = probs.argmax(axis=1).tolist()
    ids = list(range(len(CLASSES)))
    report = classification_report(labels, preds, labels=ids, target_names=CLASSES, output_dict=True, zero_division=0)
    matrix = confusion_matrix(labels, preds, labels=ids)
    return {
        "photos": len(labels),
        "correct": int(sum(p == t for p, t in zip(preds, labels))),
        "accuracy": float(accuracy_score(labels, preds)),
        "f1_macro": float(f1_score(labels, preds, labels=ids, average="macro", zero_division=0)),
        "per_class": {
            c: {
                "precision": float(report[c]["precision"]),
                "recall": float(report[c]["recall"]),
                "f1": float(report[c]["f1-score"]),
                "photos": int(report[c]["support"]),
            }
            for c in CLASSES
        },
        "confusion_matrix": {"labels": CLASSES, "rows_true_cols_predicted": matrix.tolist()},
        "examples": pick_examples(labels, probs, files, root),
    }


def pick_examples(labels: list[int], probs, files: list[Path], root: Path, n: int = N_EXAMPLES) -> dict:
    """The n most confident right answers (one per class first) and the n most confident mistakes."""
    preds = probs.argmax(axis=1)
    conf = probs.max(axis=1)

    def entry(i: int) -> dict:
        return {
            "file": files[i].relative_to(root).as_posix() if files[i].is_relative_to(root) else files[i].name,
            "true": CLASSES[labels[i]],
            "predicted": CLASSES[int(preds[i])],
            "confidence": round(float(conf[i]), 3),
        }

    right = sorted((i for i in range(len(labels)) if preds[i] == labels[i]), key=lambda i: -conf[i])
    wrong = sorted((i for i in range(len(labels)) if preds[i] != labels[i]), key=lambda i: -conf[i])

    # Prefer one right example per class, so the presentation shows all three.
    picked, seen = [], set()
    for i in right:
        if labels[i] not in seen:
            picked.append(i)
            seen.add(labels[i])
    picked += [i for i in right if i not in picked]
    return {"right": [entry(i) for i in picked[:n]], "wrong": [entry(i) for i in wrong[:n]]}


def photo_rows(probs, files: list[Path], root: Path) -> list[dict]:
    rows = []
    for path, p in zip(files, probs):
        best = int(p.argmax())
        rows.append(
            {
                "file": path.relative_to(root).as_posix(),
                "predicted": CLASSES[best],
                "predicted_bg": LABELS_BG[CLASSES[best]],
                "confidence": round(float(p[best]), 3),
            }
        )
    return rows


def dataset_sizes(data_dir: Path) -> dict:
    stats = data_dir / "stats.json"
    if stats.exists():
        splits = json.loads(stats.read_text(encoding="utf-8")).get("splits", {})
        return {s: {c: splits.get(s, {}).get(c, 0) for c in CLASSES} for s in ("train", "val", "test")}
    return {
        s: {c: len(list_photos(data_dir / s / c)) if (data_dir / s / c).is_dir() else 0 for c in CLASSES}
        for s in ("train", "val", "test")
    }


def pct(x: float) -> str:
    return f"{x * 100:.1f}%".replace(".", ",")


def table(headers: list[str], rows: list[list]) -> list[str]:
    cells = [headers] + [[str(c) for c in r] for r in rows]
    widths = [max(len(r[i]) for r in cells) for i in range(len(headers))]
    lines = ["  " + "  ".join(c.ljust(w) for c, w in zip(row, widths)) for row in cells]
    lines.insert(1, "  " + "  ".join("-" * w for w in widths))
    return lines


def summary_bg(results: dict) -> str:
    """Bulgarian summary for the documentation and the presentation."""
    lines = ["", "=" * 70, "РЕЗУЛТАТИ: класификатор на снимки към сигнали (Vigora)", "=" * 70]
    lines.append(f"Модел: {results['model']}")
    sizes = results["dataset"]
    n_train = sum(sizes["train"].values())
    n_val = sum(sizes["val"].values())
    n_test = sum(sizes["test"].values())
    lines.append(
        f"Данни: {n_train + n_val + n_test} снимки, по равно от трите класа "
        f"({n_train} за обучение, {n_val} за валидация, {n_test} за тест)."
    )

    test = results.get("test")
    if test:
        lines += [
            "",
            f"Тест върху {test['photos']} снимки, които моделът не е виждал при обучението:",
            f"  Точност: {pct(test['accuracy'])} ({test['correct']} от {test['photos']} познати)",
            f"  Macro F1: {test['f1_macro']:.3f}".replace(".", ","),
            "",
        ]
        lines += table(
            ["клас", "прецизност", "пълнота", "F1", "снимки"],
            [
                [LABELS_BG[c], pct(m["precision"]), pct(m["recall"]), f"{m['f1']:.3f}".replace(".", ","), m["photos"]]
                for c, m in test["per_class"].items()
            ],
        )
        lines += ["", "Матрица на грешките (ред = истински клас, колона = отговор на модела):"]
        matrix = test["confusion_matrix"]["rows_true_cols_predicted"]
        lines += table(
            ["истински \\ модел", *(LABELS_BG[c] for c in CLASSES)],
            [[LABELS_BG[c], *row] for c, row in zip(CLASSES, matrix)],
        )
        mistakes = test["photos"] - test["correct"]
        if mistakes:
            worst = max(
                ((i, j) for i in range(len(CLASSES)) for j in range(len(CLASSES)) if i != j),
                key=lambda ij: matrix[ij[0]][ij[1]],
            )
            lines.append(
                f"  Най-честа грешка: „{LABELS_BG[CLASSES[worst[0]]]}“ разпозната като "
                f"„{LABELS_BG[CLASSES[worst[1]]]}“ ({matrix[worst[0]][worst[1]]} от {mistakes} грешки)."
            )
        ex = test["examples"]
        if ex["right"]:
            lines += ["", "Примери, които моделът позна:"]
            lines += [f"  {e['file']}: {LABELS_BG[e['predicted']]} ({pct(e['confidence'])})" for e in ex["right"]]
        if ex["wrong"]:
            lines += ["Примери, в които сгреши:"]
            lines += [
                f"  {e['file']}: истински {LABELS_BG[e['true']]}, модел {LABELS_BG[e['predicted']]} "
                f"({pct(e['confidence'])})"
                for e in ex["wrong"]
            ]

    photos = results.get("photos")
    if photos:
        counts = {c: sum(1 for r in photos["rows"] if r["predicted"] == c) for c in CLASSES}
        lines += [
            "",
            f"Нови снимки от {photos['folder']}: {len(photos['rows'])} снимки - "
            + ", ".join(f"{LABELS_BG[c]}: {n}" for c, n in counts.items()),
        ]

    lines += ["", "Скорост (една снимка, включително подготовката на изображението):"]
    for s in results["speed"]:
        where = "видеокарта (GPU)" if s["device"] == "cuda" else "процесор (CPU)"
        lines.append(
            f"  {where}, {s['name']}: средно {s['avg_ms']:.0f} ms на снимка "
            f"(медиана {s['median_ms']:.0f} ms, 95% под {s['p95_ms']:.0f} ms)"
        )
    cpu = next((s for s in results["speed"] if s["device"] == "cpu"), None)
    if cpu:
        lines.append(
            f"  Без видеокарта, на обикновен сървър: около {1000 / cpu['avg_ms']:.0f} снимки в секунда "
            "- напълно достатъчно, защото сигналите идват един по един."
        )

    if TASK != "incident":
        lines += ["", "Ограничения:", *task_settings(TASK).classes.LIMITATIONS_BG, "=" * 70]
        return "\n".join(lines)
    lines += [
        "",
        "Ограничения:",
        f"- Обучен е върху {n_train} снимки от публични набори (снимки от интернет и кадри от "
        "пътни камери). Тестовите снимки са от същите източници, затова при истински снимки "
        "от телефон точността вероятно е по-ниска.",
        "- Познава само три класа. Всичко друго (наводнение, медицински случай, животно) ще бъде "
        "отнесено към един от тях, понякога с висока увереност.",
        "- Може да греши при нощни, размазани, далечни или частични снимки; мъгла или пара може да "
        "бъде взета за дим.",
        "- Използва се само като помощен сигнал за оператора на 112 и никога не отхвърля сигнал.",
        "- Част от данните за обучение са с неизвестен лиценз или само за некомерсиална употреба.",
        "=" * 70,
    ]
    return "\n".join(lines)


# ------------------------------------------------------------------- main


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    args = parse_args(argv)
    use_task(args.task)

    import torch

    print(f"Loading model {args.model} ...")
    model, processor, order = load_model(args.model)
    preprocess = make_preprocess(processor, args.task)
    gpu = torch.cuda.is_available()
    device = "cuda" if gpu else "cpu"

    results: dict = {
        "model": args.model,
        "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "dataset": dataset_sizes(args.data),
    }
    speed_files: list[Path] = []

    if not args.skip_test:
        test_dir = args.data / "test"
        files, labels = list_test_split(test_dir)
        if not files:
            raise SystemExit(f"No photos in {test_dir}")
        print(f"Test split: {len(files)} photos ({device.upper()})")
        probs = predict(model, preprocess, order, files, device)
        results["test"] = score_test_split(labels, probs, files, test_dir)
        speed_files = files

        from train import save_confusion_matrix

        args.out.mkdir(parents=True, exist_ok=True)
        import numpy as np

        save_confusion_matrix(np.array(results["test"]["confusion_matrix"]["rows_true_cols_predicted"]),
                              args.out / "confusion_matrix.png")

        test = results["test"]
        print(f"\nAccuracy {test['accuracy']:.3f}, macro F1 {test['f1_macro']:.3f}")
        for line in table(
            ["class", "precision", "recall", "F1", "photos"],
            [[c, f"{m['precision']:.3f}", f"{m['recall']:.3f}", f"{m['f1']:.3f}", m["photos"]]
             for c, m in test["per_class"].items()],
        ):
            print(line)
        print("\nConfusion matrix (rows = true, columns = predicted):")
        for line in table(["", *CLASSES], [[c, *row] for c, row in
                                          zip(CLASSES, test["confusion_matrix"]["rows_true_cols_predicted"])]):
            print(line)

    if args.photos:
        files = list_photos(args.photos)
        if not files:
            print(f"\nNo photos found in {args.photos}")
        else:
            print(f"\nPhotos in {args.photos}: {len(files)}")
            probs = predict(model, preprocess, order, files, device)
            rows = photo_rows(probs, files, args.photos)
            results["photos"] = {"folder": str(args.photos), "rows": rows}
            for line in table(
                ["файл", "клас", "увереност"],
                [[r["file"], r["predicted_bg"], pct(r["confidence"])] for r in rows],
            ):
                print(line)
            speed_files = speed_files or files

    print("\nMeasuring speed ...")
    results["speed"] = [measure_speed(model, preprocess, speed_files, "cpu")]
    if gpu:
        results["speed"].append(measure_speed(model, preprocess, speed_files, "cuda"))

    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "results.json").write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")

    print(summary_bg(results))
    saved = [args.out / "results.json"]
    if "test" in results:
        saved.append(args.out / "confusion_matrix.png")
    print("Saved: " + ", ".join(str(p) for p in saved))
    return 0


if __name__ == "__main__":
    sys.exit(main())
