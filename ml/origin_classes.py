"""Classes for the second model: is a report photo a real camera photo or AI-generated?

Besides the incident model (classes.py: fire / accident / normal), the scripts
in ``ml`` can train a model that tells a photo taken with a camera from an
image made by an image generator. Run them with ``--task origin``; the data
then lives in its own folders:

    ml/extra_origin/<class>/  our own photos, one folder per class (not in Git)
    ml/data_origin/           the built dataset (not in Git)
    ml/outputs_origin/        trained weights and reports (not in Git)

The base model is Ateeqq/ai-vs-human-image-detector, a SigLIP model that was
already trained to tell AI-generated images from real ones. Its own head
(labels "ai" / "hum") is replaced by a new head with our labels, so the
features it learned for spotting generated images are kept. BASE_LABELS maps
its labels to ours, so evaluate.py --compare-base can score it unchanged.

What this model does NOT do: tell whether a photo was downloaded from the
internet. Such a photo is itself a real camera photo, so nothing in its pixels
proves where it came from; only a reverse image search can. Vigora checks that
separately (the photo check), so there is no "internet" class here.

Like classes.py, this module is the single source of truth for its class list.
"""

from __future__ import annotations

MODEL_NAME = "Ateeqq/ai-vs-human-image-detector"

CLASSES: list[str] = ["real", "ai"]

# Bulgarian label shown to people for each class.
LABELS_BG: dict[str, str] = {
    "real": "снимка от камера",
    "ai": "генерирана",
}

# Labels of the base model -> our classes (for evaluate.py --compare-base).
BASE_LABELS: dict[str, str] = {"hum": "real", "ai": "ai"}

# Limitations printed at the end of the Bulgarian summary in evaluate.py.
LIMITATIONS_BG: list[str] = [
    "- Моделът НЕ разпознава снимки, свалени от интернет: такава снимка е истинска снимка от "
    "камера. За това Vigora използва отделна проверка на снимката.",
    "- Обучен е върху отворени набори от данни. Нови генератори на изображения може да не бъдат "
    "разпознати - точността върху генератора, който моделът не е виждал при обучението, е по-горе.",
    "- Силна компресия, намаляване, екранна снимка или редакция заличават част от следите, по "
    "които моделът разпознава генерирани изображения (вижте проверката с повторна компресия).",
    "- Истинските снимки в данните са главно от интернет и от COCO, а не от телефони на "
    "подателите на сигнали; при такива снимки резултатите може да са различни.",
    "- Използва се само като подсказка за оператора на 112 и никога не отхвърля сигнал.",
]

ID2LABEL: dict[int, str] = dict(enumerate(CLASSES))
LABEL2ID: dict[str, int] = {name: i for i, name in ID2LABEL.items()}

assert set(LABELS_BG) == set(CLASSES)
assert set(BASE_LABELS.values()) == set(CLASSES)
