"""Training our own photo classifier for Vigora reports.

The ``ml`` folder holds everything needed to fine-tune a Hugging Face image
model (google/vit-base-patch16-224-in21k, a ViT) so it can tell whether a
report photo shows a fire, a car accident, or nothing dangerous. It is kept
apart from the backend: the server never imports from here and does not need
torch, transformers or the other packages in ``ml/requirements-train.txt``.

Folders:
    ml/extra/<class>/  our own photos, one folder per class (not in Git)
    ml/data/           the built dataset (not in Git)
    ml/outputs/        trained weights and reports (not in Git; the model is
                       published to Hugging Face instead)

Run the scripts in this order:
    1. build_dataset.py  collect and split the photos into ml/data/
    2. train.py          fine-tune the model and save it to ml/outputs/
    3. evaluate.py       measure accuracy on the test split

This module is the single source of truth for the class list. Every other
script imports from here so the label order never drifts.
"""

from __future__ import annotations

MODEL_NAME = "google/vit-base-patch16-224-in21k"

CLASSES: list[str] = ["fire", "accident", "normal"]

# Bulgarian label shown to people for each class.
LABELS_BG: dict[str, str] = {
    "fire": "пожар",
    "accident": "катастрофа",
    "normal": "нищо опасно",
}

# Which Vigora incident type a prediction confirms (None: confirms nothing).
CONFIRMS_INCIDENT: dict[str, str | None] = {
    "fire": "fire",
    "accident": "accident",
    "normal": None,
}

ID2LABEL: dict[int, str] = dict(enumerate(CLASSES))
LABEL2ID: dict[str, int] = {name: i for i, name in ID2LABEL.items()}

assert set(LABELS_BG) == set(CLASSES)
assert set(CONFIRMS_INCIDENT) == set(CLASSES)
