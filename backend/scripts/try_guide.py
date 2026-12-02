"""Measure the situation guide on example Bulgarian texts: keyword rules vs. the language model.

1. Reports (tests/data/guide_examples.json): the chosen situation.
2. Chat replies (tests/data/guide_chat_examples.json): the answer read from a free-text reply to
   one question; "unknown" is "не знам", null is "not an answer".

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
from app.services import guide, guide_chat, guide_model

EXAMPLES = Path(__file__).resolve().parents[1] / "tests" / "data" / "guide_examples.json"
CHAT_EXAMPLES = EXAMPLES.with_name("guide_chat_examples.json")


def cut(text: str, width: int) -> str:
    return text if len(text) <= width else text[: width - 1] + "…"


def print_table(headers: list[str], rows: list[list]) -> None:
    widths = [max(len(str(r[i])) for r in [headers, *rows]) for i in range(len(headers))]
    for n, row in enumerate([headers, *rows]):
        print("  ".join(str(c).ljust(w) for c, w in zip(row, widths)))
        if n == 0:
            print("  ".join("-" * w for w in widths))


def incident_type_of(question_key: str) -> str:
    """An incident type whose situations ask this question (the prompt lists that type's situations)."""
    return next(s.incident_types[0] for s in guide.guide().situations if question_key in s.questions)


def try_chat(use_model: bool) -> None:
    """Rules vs. model on free-text chat replies: is the answer read right, and how fast."""
    examples = json.loads(CHAT_EXAMPLES.read_text(encoding="utf-8"))
    labels = guide.guide().answers
    right = {"rules": 0, "model": 0}
    times = {"rules": [], "model": []}
    rows = []
    for ex in examples:
        question = guide.guide().questions[ex["question"]].text
        started = time.perf_counter()
        rules = guide_chat.read_answer_rules(ex["question"], ex["text"])
        times["rules"].append(time.perf_counter() - started)
        right["rules"] += rules == ex["expected"]

        model_cell, model_time = "-", ""
        if use_model:
            started = time.perf_counter()
            try:
                reading = guide_model.interpret_reply(incident_type_of(ex["question"]), ex["question"], ex["text"], {})
            except Exception as error:  # noqa: BLE001 - show it and go on
                reading = None
                print(f"  model error on '{cut(ex['text'], 30)}': {error}")
            spent = time.perf_counter() - started
            times["model"].append(spent)
            # As in the chat: the rules first, the model when they give nothing.
            combined = rules or (reading.answer if reading else None)
            right["model"] += combined == ex["expected"]
            ack = reading.ack if reading and reading.ack else "(обичайният текст)"
            model_cell = f"{'✓' if combined == ex['expected'] else '✗'} {labels.get(combined, '-')} | {cut(ack, 40)}"
            model_time = f"{spent:.1f} s"
        rows.append([cut(question, 30), cut(ex["text"], 36), labels.get(ex["expected"], "-"),
                     f"{'✓' if rules == ex['expected'] else '✗'} {labels.get(rules, '-')}", model_cell, model_time])

    print_table(["въпрос", "отговор в чата", "очаквано", "правила", "с модела | потвърждение", "време"], rows)
    total = len(examples)
    print(f"\nЧат, правила: {right['rules']}/{total} ({right['rules'] / total:.0%}), "
          f"средно {sum(times['rules']) / total * 1000:.2f} ms на отговор")
    if use_model:
        print(f"Чат, с модела: {right['model']}/{total} ({right['model'] / total:.0%}), "
              f"средно {sum(times['model']) / total:.1f} s на отговор "
              f"(в чата се чака най-много {guide_chat.MODEL_WAIT_S:.0f} s)")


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

    print_table(["текст", "очаквано", "ключови думи", "модел (след сливане)", "време"], rows)

    total = len(examples)
    print(f"\nТочност по ключови думи: {right['rules']}/{total} ({right['rules'] / total:.0%}), "
          f"средно {sum(times['rules']) / total * 1000:.1f} ms на текст")
    if use_model:
        print(f"Точност с модела:        {right['model']}/{total} ({right['model'] / total:.0%}), "
              f"средно {sum(times['model']) / total:.1f} s на текст ({settings.guide_model_id})")
    else:
        print("Моделът не е пуснат (GUIDE_MODEL_ENABLED=false или няма torch/transformers; виж --model).")

    print("\n--- Отговори в чата ---\n")
    try_chat(use_model)
    return 0


if __name__ == "__main__":
    sys.exit(main())
