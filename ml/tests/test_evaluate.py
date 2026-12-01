"""Tests for the report parts of evaluate.py, using made-up predictions (no model)."""

from pathlib import Path

import numpy as np

from classes import CLASSES
from evaluate import pick_examples, photo_rows, score_test_split, summary_bg

ROOT = Path("data/test")


def fake_predictions():
    """Two photos per class; one 'normal' photo is predicted as 'accident'."""
    labels = [0, 0, 1, 1, 2, 2]
    probs = np.array(
        [
            [0.95, 0.03, 0.02],
            [0.80, 0.10, 0.10],
            [0.05, 0.90, 0.05],
            [0.10, 0.70, 0.20],
            [0.05, 0.05, 0.90],
            [0.05, 0.85, 0.10],  # wrong: normal -> accident
        ]
    )
    files = [ROOT / CLASSES[label] / f"{CLASSES[label]}_{i}.jpg" for i, label in enumerate(labels)]
    return labels, probs, files


def test_report_counts_and_metrics():
    labels, probs, files = fake_predictions()
    report = score_test_split(labels, probs, files, ROOT)
    assert report["photos"] == 6
    assert report["correct"] == 5
    assert abs(report["accuracy"] - 5 / 6) < 1e-9
    assert report["per_class"]["fire"]["recall"] == 1.0
    assert report["per_class"]["normal"]["recall"] == 0.5
    assert report["confusion_matrix"]["rows_true_cols_predicted"] == [[2, 0, 0], [0, 2, 0], [0, 1, 1]]


def test_examples_show_each_class_and_the_mistake():
    labels, probs, files = fake_predictions()
    ex = pick_examples(labels, probs, files, ROOT)
    assert sorted(e["true"] for e in ex["right"]) == sorted(CLASSES)
    assert ex["wrong"] == [
        {"file": "normal/normal_5.jpg", "true": "normal", "predicted": "accident", "confidence": 0.85}
    ]


def test_photo_rows_use_bulgarian_names():
    probs = np.array([[0.1, 0.2, 0.7]])
    rows = photo_rows(probs, [Path("photos/a.jpg")], Path("photos"))
    assert rows == [{"file": "a.jpg", "predicted": "normal", "predicted_bg": "нищо опасно", "confidence": 0.7}]


def test_summary_in_bulgarian_has_results_speed_and_limitations():
    labels, probs, files = fake_predictions()
    results = {
        "model": "ml/outputs",
        "dataset": {s: {c: n for c in CLASSES} for s, n in (("train", 8), ("val", 1), ("test", 2))},
        "test": score_test_split(labels, probs, files, ROOT),
        "speed": [{"device": "cpu", "name": "x86", "avg_ms": 100.0, "median_ms": 95.0, "p95_ms": 130.0}],
    }
    text = summary_bg(results)
    assert "Точност: 83,3% (5 от 6 познати)" in text
    assert "Най-честа грешка: „нищо опасно“ разпозната като „катастрофа“" in text
    assert "средно 100 ms на снимка" in text
    assert "около 10 снимки в секунда" in text
    assert "Ограничения:" in text
    assert "никога не отхвърля сигнал" in text
