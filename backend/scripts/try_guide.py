"""Measure the situation guide on 20 example Bulgarian texts: keyword rules vs. the language model.

Reads backend/tests/data/guide_examples.json (text, type, expected situation) and prints a table
with the rules' and the model's situation, the time per text and the accuracy of each. A text
counts as right when the expected situation is among the ones chosen (at most two).

The model runs only when it is available: GUIDE_MODEL_ENABLED=true (or --model) and the packages
in requirements-vision.txt installed. The first run downloads it once.

Run in backend/:
    python -m scripts.try_guide [--model]
"""

import argparse
import json
import sys
import time
from pathlib import Path

from app.config import settings
from app.services import guide, guide_model

EXAMPLES = Path(__file__).resolve().parents[1] / "tests" / "data" / "guide_examples.json"


def cut(text: str, width: int) -> str:
    return text if len(text) <= width else text[: width - 1] + "…"


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Rules vs. language model on example texts.")
    parser.add_argument("--model", action="store_true", help="try the model even if GUIDE_MODEL_ENABLED is false")
    args = parser.parse_args(argv)
    if args.model:
        settings.guide_model_enabled = True

    examples = json.loads(EXAMPLES.read_text(encoding="utf-8"))
    use_model = guide_model.is_available()
    if args.model and not use_model:
        print("The model can't run: install requirements-vision.txt (torch, transformers).")
    if use_model:
        print(f"Loading {settings.guide_model_id} ...")
        started = time.perf_counter()
        guide_model._load()
        print(f"Loaded in {time.perf_counter() - started:.0f} s\n")

    rows = []
    right = {"rules": 0, "model": 0}
    times = {"rules": [], "model": []}
    for ex in examples:
        started = time.perf_counter()
        rules = guide.analyse_rules(ex["type"], ex["text"])
        times["rules"].append(time.perf_counter() - started)
        rules_ok = ex["expected"] in rules.situations
        right["rules"] += rules_ok

        model_cell, model_time = "-", ""
        if use_model:
            started = time.perf_counter()
            try:
                model = guide_model.analyser.analyse(ex["type"], ex["text"], {})
            except Exception as error:  # noqa: BLE001 - show it and go on
                model = None
                print(f"  model error on '{cut(ex['text'], 30)}': {error}")
            spent = time.perf_counter() - started
            times["model"].append(spent)
            merged = guide.merge(ex["type"], rules, model)
            model_ok = ex["expected"] in merged.situations
            right["model"] += model_ok
            chosen = ",".join(model.situations) if model and model.situations else "(няма)"
            model_cell = f"{'✓' if model_ok else '✗'} {chosen}"
            model_time = f"{spent:.1f} s"
        rows.append(
            [cut(ex["text"], 44), ex["expected"], f"{'✓' if rules_ok else '✗'} {','.join(rules.situations)}",
             model_cell, model_time]
        )

    headers = ["текст", "очаквано", "ключови думи", "модел (след сливане)", "време"]
    widths = [max(len(str(r[i])) for r in [headers, *rows]) for i in range(len(headers))]
    for n, row in enumerate([headers, *rows]):
        print("  ".join(str(c).ljust(w) for c, w in zip(row, widths)))
        if n == 0:
            print("  ".join("-" * w for w in widths))

    total = len(examples)
    print(f"\nТочност по ключови думи: {right['rules']}/{total} ({right['rules'] / total:.0%}), "
          f"средно {sum(times['rules']) / total * 1000:.1f} ms на текст")
    if use_model:
        print(f"Точност с модела:        {right['model']}/{total} ({right['model'] / total:.0%}), "
              f"средно {sum(times['model']) / total:.1f} s на текст ({settings.guide_model_id})")
    else:
        print("Моделът не е пуснат (GUIDE_MODEL_ENABLED=false или няма torch/transformers; виж --model).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
