"""Classes for the second model: where a report photo comes from.

Besides the incident model (classes.py: fire / accident / normal), the scripts
in ``ml`` can train a model that tells whether a photo attached to a report was
taken on the spot, was made by an image generator, or was copied from the
internet. Run them with ``--task origin``; the data then lives in its own
folders:

    ml/extra_origin/<class>/  our own photos, one folder per class (not in Git)
    ml/data_origin/           the built dataset (not in Git)
    ml/outputs_origin/        trained weights and reports (not in Git)

The base model is Ateeqq/ai-vs-human-image-detector, a SigLIP model that was
already trained to tell AI-generated images from real ones. Its own two-class
head is replaced by a new three-class head (ignore_mismatched_sizes=True), so
the features it learned for spotting generated images are kept.

How hard each class is, honestly:
    real      a photo taken with a phone at the scene. The model learns it
              from camera traces (sensor noise, lens, JPEG from the phone).
    ai        a generated image. The base model already knows these traces
              well, but new generators keep appearing and an image that was
              compressed, resized or screenshotted loses much of them.
    internet  a real photo that was downloaded and re-uploaded. This is the
              hardest class: such a photo is itself a real camera photo, so
              nothing in its pixels proves where it came from. The model can
              only learn weak hints (heavy recompression, resizing, crops,
              watermarks, a "too good" stock-photo look) and will mix it up
              with "real" often. Only a reverse image search can really prove
              that a photo is from the internet; this class is a hint for the
              112 operator, never proof.

Like classes.py, this module is the single source of truth for its class list.
"""

from __future__ import annotations

MODEL_NAME = "Ateeqq/ai-vs-human-image-detector"

CLASSES: list[str] = ["real", "ai", "internet"]

# Bulgarian label shown to people for each class.
LABELS_BG: dict[str, str] = {
    "real": "снимка от мястото",
    "ai": "генерирана",
    "internet": "от интернет",
}

# Limitations printed at the end of the Bulgarian summary in evaluate.py.
LIMITATIONS_BG: list[str] = [
    "- „От интернет“ е най-трудният клас: такава снимка сама по себе си е истинска снимка от "
    "камера, затова моделът я бърка често със „снимка от мястото“. Само търсене по изображение "
    "може да докаже, че снимката е от интернет.",
    "- Нови генератори на изображения, силна компресия, намаляване или екранна снимка "
    "заличават следите, по които моделът разпознава генерирани изображения.",
    "- Използва се само като помощен сигнал за оператора на 112 и никога не отхвърля сигнал.",
]

ID2LABEL: dict[int, str] = dict(enumerate(CLASSES))
LABEL2ID: dict[str, int] = {name: i for i, name in ID2LABEL.items()}

assert set(LABELS_BG) == set(CLASSES)
