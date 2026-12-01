"""Model card (English + Bulgarian) of the photo origin model, for train.py --task origin --push-to-hub."""

from __future__ import annotations

import json
from pathlib import Path

from origin_classes import CLASSES, LABELS_BG

MODE_TEXT = {
    "full": ("by fine-tuning the whole model", "с дообучение на целия модел"),
    "freeze-backbone": (
        "by training only the new classification layer (the SigLIP base frozen)",
        "като е обучаван само новият класификационен слой (основата SigLIP е замразена)",
    ),
    "fast": (
        "by training only the new classification layer on image features computed once with the frozen SigLIP base",
        "като е обучаван само новият класификационен слой върху признаци на снимките, изчислени веднъж "
        "със замразената основа SigLIP",
    ),
}


def _read_json(path: Path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def build_origin_model_card(repo: str, metrics: dict, data_dir: Path) -> str:
    """Model card text for the Hugging Face repo; licenses come from <data_dir>/sources.json."""
    sources = [s for s in _read_json(data_dir / "sources.json", []) if s.get("images_used")]
    stats = _read_json(data_dir / "stats.json", {})
    hub_datasets = sorted({s["link"].removeprefix("https://huggingface.co/datasets/")
                           for s in sources if s["link"].startswith("https://huggingface.co/datasets/")})
    holdout = stats.get("holdout_source")
    fmt = stats.get("image_format", {})

    test = metrics["test"]
    counts = metrics["dataset"]
    training = metrics["training"]
    how_en, how_bg = MODE_TEXT[training.get("mode", "full")]
    epochs = training.get("epochs_run", training["epochs"])
    base = metrics["base_model"]

    def source_rows() -> str:
        rows = []
        for s in sources:
            name = f"[{s['name']}]({s['link']})" if s["link"].startswith("http") else s["name"]
            lic = s.get("license") or "unknown / неизвестен"
            if s.get("note"):
                lic += f" ({s['note']})"
            rows.append(f"| {name} | {lic} | {s['images_used']} |")
        return "\n".join(rows) or "| - | - | - |"

    def class_rows(bg: bool) -> str:
        rows = []
        for c in CLASSES:
            p = test["per_class"][c]
            rows.append(
                f"| {LABELS_BG[c] if bg else c} | {p['precision']:.3f} | {p['recall']:.3f} | {p['f1']:.3f} | {p['support']} |"
            )
        return "\n".join(rows)

    yaml_datasets = "".join(f"\n- {d}" for d in hub_datasets)
    format_en = format_bg = ""
    if fmt:
        q = fmt.get("jpeg_quality", [80, 95])
        format_en = (
            f"Every image of both classes was converted the same way (RGB JPEG, longer side at most "
            f"{fmt.get('max_side', 1024)} px, JPEG quality random between {q[0]} and {q[1]}, all metadata removed), "
            "so the model can't tell the classes apart by file format, size or metadata."
        )
        format_bg = (
            f"Всички снимки от двата класа са преобразувани по един и същи начин (RGB JPEG, по-дългата страна "
            f"най-много {fmt.get('max_side', 1024)} px, качество на JPEG случайно между {q[0]} и {q[1]}, без "
            "метаданни), за да не може моделът да различава класовете по формат, размер или метаданни."
        )
    holdout_en = holdout_bg = ""
    if holdout:
        holdout_en = (
            f"All images of `{holdout}` were kept out of training and validation and are only in the test "
            "split, to measure how the model does on a generator it has never seen (`ml/evaluate.py --task origin` "
            "reports it separately)."
        )
        holdout_bg = (
            f"Всички снимки от `{holdout}` са само в тестовите данни (не са използвани при обучението), за да се "
            "види как се справя моделът с генератор, който не е виждал."
        )

    return f"""---
library_name: transformers
pipeline_tag: image-classification
base_model: {base}
license: other
language:
- en
- bg
tags:
- image-classification
- siglip
- ai-image-detection
datasets:{yaml_datasets}
metrics:
- accuracy
- f1
---

# Vigora photo origin model

Tells **real camera photos** from **AI-generated images** for photos attached to
emergency reports in Vigora.

| class | Bulgarian | meaning |
|---|---|---|
| `real` | {LABELS_BG['real']} | a photo taken with a camera |
| `ai` | {LABELS_BG['ai']} | an image made by an image generator |

**What it does not do:** it does NOT detect photos downloaded from the internet.
Such a photo is a real camera photo, so the model calls it `real`; Vigora checks
for copied photos separately (the photo check).

**How it is used:** only as a hint for the 112 operator. It never rejects a report.

## How it was made

Fine-tuned from [{base}](https://huggingface.co/{base}) (SigLIP, already trained to
spot AI-generated images) with a new two-class head, {how_en}: {epochs:g} epochs,
learning rate {training['learning_rate']:g}, batch size {training['batch_size']},
the best epoch chosen by validation macro F1.

Trained only on open datasets: {counts['train']} train, {counts['validation']} validation and
{counts['test']} test images, exact and near duplicates removed. {format_en}
{holdout_en}

| dataset | license | images used |
|---|---|---|
{source_rows()}

## Test results

Accuracy **{test['accuracy']:.3f}**, macro F1 **{test['f1']:.3f}** on {counts['test']} test images.

| class | precision | recall | F1 | images |
|---|---|---|---|---|
{class_rows(bg=False)}

![Confusion matrix](confusion_matrix.png)

## Limitations

- Does not detect photos downloaded from the internet (see above).
- New image generators may not be recognised; see the result on the held-out generator.
- Strong compression, resizing, screenshots or edits remove part of the traces it relies on.
- The real photos come from open datasets (largely web photos and COCO), not from the phones
  of people who send reports; results on such photos may differ.
- A hint for the operator only, never a reason to reject a report.

## Usage

```python
from transformers import pipeline

classifier = pipeline("image-classification", model="{repo}")
classifier("photo.jpg")
```

---

# Vigora: модел за произхода на снимки

Различава **истински снимки от камера** от **изображения, генерирани с изкуствен интелект**,
за снимките към сигналите във Vigora.

| клас | значение |
|---|---|
| `real` | {LABELS_BG['real']}: снимка, направена с камера |
| `ai` | {LABELS_BG['ai']}: изображение от генератор на изображения |

**Какво НЕ прави:** НЕ разпознава снимки, свалени от интернет. Такава снимка е истинска
снимка от камера и моделът я определя като `real`; Vigora проверява за копирани снимки
отделно (проверката на снимката).

**Как се използва:** само като подсказка за оператора на 112. Никога не отхвърля сигнал.

## Как е обучен

Дообучен от [{base}](https://huggingface.co/{base}) (SigLIP, вече обучен да разпознава
генерирани изображения) с нов класификационен слой за двата класа, {how_bg}: {epochs:g} епохи,
скорост на обучение {training['learning_rate']:g}, размер на партидата {training['batch_size']};
избрана е най-добрата епоха по macro F1 на валидационните данни.

Обучен е само върху отворени набори от данни: {counts['train']} снимки за обучение,
{counts['validation']} за валидация и {counts['test']} за тест, без еднакви и почти еднакви снимки.
{format_bg}
{holdout_bg}

| набор от данни | лиценз | използвани снимки |
|---|---|---|
{source_rows()}

## Резултати от теста

Точност **{test['accuracy']:.3f}**, macro F1 **{test['f1']:.3f}** върху {counts['test']} тестови снимки.

| клас | прецизност | пълнота | F1 | снимки |
|---|---|---|---|---|
{class_rows(bg=True)}

## Ограничения

- Не разпознава снимки, свалени от интернет (вижте по-горе).
- Нови генератори на изображения може да не бъдат разпознати; вижте резултата върху генератора,
  който не е използван при обучението.
- Силна компресия, намаляване, екранна снимка или редакция заличават част от следите, по които
  моделът разпознава генерирани изображения.
- Истинските снимки са от отворени набори (главно снимки от интернет и COCO), а не от телефоните
  на подателите на сигнали; при такива снимки резултатите може да са различни.
- Само подсказка за оператора, никога причина да се отхвърли сигнал.
"""
