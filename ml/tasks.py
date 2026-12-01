"""Which model the scripts in ml/ work on (the --task option).

    incident  fire / accident / normal (classes.py), the default
    origin    real / ai / internet (origin_classes.py): where a photo comes from

build_dataset.py, train.py and evaluate.py all call task_settings() to get the
class list, folders and base model of the chosen task, so the two models never
share data or outputs.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

import classes
import origin_classes

ML_DIR = Path(__file__).resolve().parent

TASKS = ("incident", "origin")
DEFAULT_TASK = "incident"


@dataclass(frozen=True)
class TaskSettings:
    name: str
    classes: ModuleType  # classes.py or origin_classes.py
    data_dir: Path  # built dataset (build_dataset.py --out, train.py / evaluate.py --data)
    out_dir: Path  # trained model and reports (train.py / evaluate.py --out)
    extra_dir: Path  # our own photos, one folder per class
    model_name: str  # base model to fine-tune
    downloads: bool  # build_dataset.py has public datasets for this task


def task_settings(task: str = DEFAULT_TASK) -> TaskSettings:
    if task == "incident":
        return TaskSettings(
            name="incident",
            classes=classes,
            data_dir=ML_DIR / "data",
            out_dir=ML_DIR / "outputs",
            extra_dir=ML_DIR / "extra",
            model_name=classes.MODEL_NAME,
            downloads=True,
        )
    if task == "origin":
        return TaskSettings(
            name="origin",
            classes=origin_classes,
            data_dir=ML_DIR / "data_origin",
            out_dir=ML_DIR / "outputs_origin",
            extra_dir=ML_DIR / "extra_origin",
            model_name=origin_classes.MODEL_NAME,
            downloads=False,
        )
    raise ValueError(f"unknown task {task!r} (choose from {', '.join(TASKS)})")


def add_task_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--task",
        choices=TASKS,
        default=DEFAULT_TASK,
        help="incident: fire / accident / normal (default); origin: real / ai / internet",
    )
