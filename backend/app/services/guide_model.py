"""A local language model that reads the citizen's text for the situation guide.

The model (settings.guide_model_id, BgGPT by default) picks, from our fixed list only, the
situation, the facts the text already gives and the questions still missing. It is optional: it
runs only when GUIDE_MODEL_ENABLED is true and the packages in requirements-vision.txt are
installed. torch and transformers are imported inside functions, so the server starts and the
tests run without them. It runs on this server; the text never leaves it.

Its answer is never trusted: parse_output keeps only keys that exist in the list, and the steps
for the citizen always come from the list (services/guide), never from the model. On any error,
timeout or empty answer the rules' result stays.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from functools import cache

from app.config import settings
from app.rules import get_type
from app.services import guide

logger = logging.getLogger(__name__)

SUMMARY_MAX = 160
TEXT_MAX = 1500  # longer reports are cut before they go into the prompt
MAX_SITUATIONS = 2

# The whole prompt, in Bulgarian. Fields in {braces} are filled in by build_prompt.
PROMPT = """Ти помагаш на оператор на спешния телефон 112. Прочети сигнала на гражданин и избери само от списъците по-долу.

Тип на сигнала: {incident_type}
Текст от гражданина:
\"\"\"
{text}
\"\"\"
Отговори на гражданина на въпроси досега:
{answers}

Ситуации (ключ: описание):
{situations}

Въпроси (ключ: въпрос):
{questions}

Върни САМО един JSON обект, без никакъв друг текст, в този вид:
{{"situations": ["ключ на ситуация"], "facts": {{"ключ на въпрос": "да"}}, "missing_questions": ["ключ на въпрос"], "summary": "едно изречение"}}

Правила:
- situations: 1 или 2 ключа от списъка с ситуации, които най-добре описват сигнала.
- facts: само въпросите, на които текстът или отговорите дават ясен отговор; стойност "да", "не" или "не знам".
- missing_questions: ключове на важни въпроси, на които още няма отговор.
- summary: едно изречение на български, най-много 20 думи, само факти от текста.
- Използвай само ключовете от списъците. Не давай съвети и не измисляй нищо."""

_model = None
_tokenizer = None
_load_lock = threading.Lock()
_generate_lock = threading.Lock()  # one generation at a time: the model is shared


# ------------------------------------------------------------- availability and loading


@cache
def _libraries_installed() -> bool:
    try:
        import torch  # noqa: F401
        import transformers  # noqa: F401
    except ImportError:
        return False
    return True


def is_available() -> bool:
    """True when the guide model is turned on and torch and transformers can be imported."""
    return settings.guide_model_enabled and _libraries_installed()


def _load():
    """Load the tokenizer and the model once (downloaded on first use, then cached)."""
    global _model, _tokenizer
    with _load_lock:
        if _model is None:
            import torch
            from transformers import AutoModelForCausalLM, AutoTokenizer

            gpu = torch.cuda.is_available()
            logger.info("Loading guide model %s on %s", settings.guide_model_id, "GPU" if gpu else "CPU")
            tokenizer = AutoTokenizer.from_pretrained(settings.guide_model_id)
            model = AutoModelForCausalLM.from_pretrained(
                settings.guide_model_id, dtype=torch.float16 if gpu else torch.bfloat16
            )
            model.to("cuda" if gpu else "cpu")
            model.eval()
            _tokenizer, _model = tokenizer, model
        return _model, _tokenizer


def warm_up() -> None:
    """Load the model ahead of the first report. Errors are logged; the next report tries again."""
    try:
        _load()
    except Exception:  # noqa: BLE001 - the guide model is optional
        logger.exception("Could not load guide model %s", settings.guide_model_id)


# ------------------------------------------------------------- the prompt


def build_prompt(incident_type: str, text: str, answers: dict[str, str]) -> str:
    data = guide.guide()
    situations = [s for s in data.situations if incident_type in s.incident_types]
    answer_lines = [
        f"- {data.questions[k].text} {data.answers.get(v, v)}" for k, v in answers.items() if k in data.questions
    ]
    return PROMPT.format(
        incident_type=get_type(incident_type).label,
        text=" ".join(text.split())[:TEXT_MAX] or "(няма текст)",
        answers="\n".join(answer_lines) or "(няма)",
        situations="\n".join(f"- {s.key}: {s.title}" for s in situations),
        questions="\n".join(f"- {k}: {q.text}" for k, q in data.questions.items()),
    )


def _generate(prompt: str) -> str:
    """The model's raw answer to the prompt (chat template, greedy decoding). Slow: run it in a thread."""
    import torch

    model, tokenizer = _load()
    messages = [{"role": "user", "content": prompt}]
    inputs = tokenizer.apply_chat_template(
        messages, add_generation_prompt=True, return_tensors="pt", return_dict=True
    ).to(model.device)
    with _generate_lock, torch.inference_mode():
        output = model.generate(
            **inputs,
            max_new_tokens=settings.guide_model_max_new_tokens,
            do_sample=False,  # greedy: the same text always gives the same answer
            max_time=settings.guide_model_timeout_s,  # the model stops itself in time
            pad_token_id=tokenizer.eos_token_id,
        )
    new_tokens = output[0, inputs["input_ids"].shape[1] :]
    return tokenizer.decode(new_tokens, skip_special_tokens=True)


# ------------------------------------------------------------- reading the answer


def first_json_object(raw: str) -> dict | None:
    """The first {...} in the text that is valid JSON, ignoring anything around it."""
    decoder = json.JSONDecoder()
    start = raw.find("{")
    while start != -1:
        try:
            value, _ = decoder.raw_decode(raw, start)
        except json.JSONDecodeError:
            start = raw.find("{", start + 1)
            continue
        if isinstance(value, dict):
            return value
        start = raw.find("{", start + 1)
    return None


def parse_output(raw: str, incident_type: str) -> guide.GuideResult | None:
    """Turn the model's answer into a GuideResult, keeping only keys that exist in the list.

    Returns None when nothing usable is left (no valid situation and no valid fact).
    """
    data = guide.guide()
    found = first_json_object(raw or "")
    if found is None:
        return None
    by_label = {label: key for key, label in data.answers.items()}  # "да" -> "yes"
    applicable = {s.key for s in data.situations if incident_type in s.incident_types}

    situations = found.get("situations")
    situations = [k for k in situations if isinstance(k, str) and k in applicable] if isinstance(situations, list) else []
    situations = list(dict.fromkeys(situations))[:MAX_SITUATIONS]

    facts = {}
    raw_facts = found.get("facts")
    if isinstance(raw_facts, dict):
        for key, value in raw_facts.items():
            question = data.questions.get(key)
            option = by_label.get(value.strip().lower(), value) if isinstance(value, str) else None
            if question is not None and option in question.options:
                facts[key] = option

    missing = found.get("missing_questions")
    missing = [k for k in missing if isinstance(k, str) and k in data.questions and k not in facts] if isinstance(missing, list) else []

    summary = found.get("summary")
    summary = " ".join(summary.split())[:SUMMARY_MAX] if isinstance(summary, str) else ""

    if not situations and not facts:
        return None
    return guide.GuideResult(
        source=guide.SOURCE_MODEL,
        situations=tuple(situations),
        facts=facts,
        flags=(),
        steps=(),
        open_questions=tuple(dict.fromkeys(missing)),
        summary=summary,
    )


class LocalModelAnalyser:
    """The GuideAnalyser for the local language model."""

    source = guide.SOURCE_MODEL

    def analyse(self, incident_type: str, text: str, answers: dict[str, str]) -> guide.GuideResult | None:
        started = time.perf_counter()
        raw = _generate(build_prompt(incident_type, text, answers))
        result = parse_output(raw, incident_type)
        logger.info(
            "Guide model: %.1f s, %s", time.perf_counter() - started, "usable answer" if result else "no usable answer"
        )
        return result


analyser = LocalModelAnalyser()
