"""A local language model that reads the citizen's text for the situation guide.

The model (settings.guide_model_id, BgGPT by default) picks, from our fixed list only, the
situation, the facts the text already gives and the questions still missing. It is optional: it
runs only when GUIDE_MODEL_ENABLED is true and the packages in requirements-vision.txt are
installed. torch and transformers are imported inside functions, so the server starts and the
tests run without them. It runs on this server; the text never leaves it.

Its answer is never trusted: parse_output keeps only keys that exist in the list, and the steps
for the citizen always come from the list (services/guide), never from the model. On any error,
timeout or empty answer the rules' result stays.

interpret_reply reads one free-text chat message the same way (see services/guide_chat): the
answer to the last question, other facts, a new situation and a short acknowledgement that only
repeats what the citizen said. The acknowledgement is checked by safe_ack; the steps and the
questions in the chat always come from the list.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import dataclass, field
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


def _generate(prompt: str, max_new_tokens: int | None = None) -> str:
    """The model's raw answer to the prompt (chat template, greedy decoding). Slow: run it in a thread.

    max_new_tokens: a smaller limit for short answers (the chat); the setting by default.
    """
    import torch

    model, tokenizer = _load()
    messages = [{"role": "user", "content": prompt}]
    inputs = tokenizer.apply_chat_template(
        messages, add_generation_prompt=True, return_tensors="pt", return_dict=True
    ).to(model.device)
    with _generate_lock, torch.inference_mode():
        output = model.generate(
            **inputs,
            max_new_tokens=max_new_tokens or settings.guide_model_max_new_tokens,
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


# ------------------------------------------------------------- one chat reply


CHAT_MAX_NEW_TOKENS = 120
CHAT_TEXT_MAX = 500
ACK_MAX_CHARS = 120
ACK_MAX_WORDS = 15

# The chat prompt, in Bulgarian. Fields in {braces} are filled in by build_reply_prompt.
CHAT_PROMPT = """Ти помагаш на оператор на спешния телефон 112. Гражданин, подал сигнал, пише в чата. Прочети съобщението му и избери само от списъците по-долу.

Тип на сигнала: {incident_type}
Последен въпрос към гражданина: {question}
Позволени отговори на този въпрос (ключ: значение): {options}
Вече известно:
{known}

Съобщение от гражданина:
\"\"\"
{text}
\"\"\"

Ситуации (ключ: описание):
{situations}

Въпроси (ключ: въпрос):
{questions}

Върни САМО един JSON обект, без никакъв друг текст, в този вид:
{{"answer": "ключ на отговор или null", "facts": {{"ключ на въпрос": "да"}}, "situations": [], "ack": "едно кратко изречение"}}

Правила:
- answer: ключ от позволените отговори, само ако съобщението отговаря на последния въпрос; иначе null.
- facts: други въпроси, на които съобщението ясно отговаря; стойност "да", "не" или "не знам".
- situations: 0 до 2 ключа от списъка, само ако съобщението показва нова ситуация.
- ack: едно спокойно изречение на български, най-много 15 думи, което само повтаря казаното от гражданина, например "Разбрах, човекът не диша."
- Не давай съвети, не задавай въпроси, не пиши числа и не измисляй нищо."""

# Words an acknowledgement must not contain: medicines, doses and advice. Matched like the
# list's keywords: a word stem at the start of a word, a trailing space means the whole word.
ACK_BLOCKED = (
    "мг ", "милиграм", "мл ", "доз", "таблет", "хапч", "капк", "сироп", "инжекц", "ампул", "лекарств",
    "аспирин", "парацетамол", "ибупрофен", "аналгин", "нитроглицерин", "адреналин", "антибиотик",
    "дайте", "дай ", "натиснете", "натисни", "направете", "направи ", "сложете", "сложи ",
    "изпийте", "пийте", "вземете", "трябва", "опитайте", "обърнете",
)
LINK_MARKS = ("://", "www.", "@", ".com", ".bg", ".org", ".net")


@dataclass(frozen=True)
class ChatReading:
    """What the model understood from one chat message, limited to keys from the list."""

    answer: str | None = None  # an option of the last question
    facts: dict[str, str] = field(default_factory=dict)  # other question key -> option
    situations: tuple[str, ...] = ()  # situation keys of the incident type
    ack: str | None = None  # None when the model's sentence did not pass safe_ack


def build_reply_prompt(incident_type: str, question_key: str | None, text: str, known: dict[str, str]) -> str:
    data = guide.guide()
    if question_key in data.questions:
        question = data.questions[question_key]
        question_text = question.text
        options = ", ".join(f"{o}: {data.answers[o]}" for o in question.options)
    else:
        question_text, options = "(няма)", "(няма)"
    known_lines = [
        f"- {data.questions[k].text} {data.answers.get(v, v)}" for k, v in known.items() if k in data.questions
    ]
    return CHAT_PROMPT.format(
        incident_type=get_type(incident_type).label,
        question=question_text,
        options=options,
        known="\n".join(known_lines) or "(нищо)",
        text=" ".join(text.split())[:CHAT_TEXT_MAX] or "(празно)",
        situations="\n".join(f"- {s.key}: {s.title}" for s in data.situations if incident_type in s.incident_types),
        questions="\n".join(f"- {k}: {q.text}" for k, q in data.questions.items()),
    )


def safe_ack(value) -> str | None:
    """The model's acknowledgement when it is safe to show, otherwise None.

    Safe: a non-empty sentence of at most ACK_MAX_CHARS characters and ACK_MAX_WORDS words,
    with no digits, no links, no question mark and none of the blocked words.
    """
    if not isinstance(value, str):
        return None
    text = " ".join(value.split()).strip("\"'„“” ")
    lowered = text.lower()
    if not text or len(text) > ACK_MAX_CHARS or len(text.split()) > ACK_MAX_WORDS:
        return None
    if any(c.isdigit() for c in text) or "?" in text or any(mark in lowered for mark in LINK_MARKS):
        return None
    normalized = guide.normalize(text)
    if any(guide.has_keyword(normalized, word) for word in ACK_BLOCKED):
        return None
    return text


def _option(value, allowed) -> str | None:
    """'да' or 'yes' -> 'yes', when it is one of the allowed options."""
    if not isinstance(value, str):
        return None
    by_label = {label: key for key, label in guide.guide().answers.items()}
    option = by_label.get(value.strip().lower(), value.strip().lower())
    return option if option in allowed else None


def parse_reply(raw: str, incident_type: str, question_key: str | None) -> ChatReading | None:
    """Turn the model's chat answer into a ChatReading. Unknown keys and values are dropped.

    Returns None when there is no JSON object at all. Anything else the model wrote (steps,
    questions, other fields) is ignored.
    """
    data = guide.guide()
    found = first_json_object(raw or "")
    if found is None:
        return None
    question = data.questions.get(question_key) if question_key else None

    facts = {}
    raw_facts = found.get("facts")
    if isinstance(raw_facts, dict):
        for key, value in raw_facts.items():
            if key in data.questions and (option := _option(value, data.questions[key].options)):
                facts[key] = option

    answer = _option(found.get("answer"), question.options) if question else None
    if question is not None and answer is None and question_key in facts:
        answer = facts[question_key]  # the model put the answer among the facts
    facts.pop(question_key, None)

    applicable = {s.key for s in data.situations if incident_type in s.incident_types and not s.fallback}
    situations = found.get("situations")
    situations = [k for k in situations if isinstance(k, str) and k in applicable] if isinstance(situations, list) else []

    return ChatReading(
        answer=answer,
        facts=facts,
        situations=tuple(dict.fromkeys(situations))[:MAX_SITUATIONS],
        ack=safe_ack(found.get("ack")),
    )


def interpret_reply(
    incident_type: str, last_question: str | None, citizen_text: str, known_facts: dict[str, str]
) -> ChatReading | None:
    """Read one free-text chat message with the model. Slow: run it in a worker thread."""
    started = time.perf_counter()
    raw = _generate(build_reply_prompt(incident_type, last_question, citizen_text, known_facts), CHAT_MAX_NEW_TOKENS)
    reading = parse_reply(raw, incident_type, last_question)
    logger.info("Guide model (chat): %.1f s, %s", time.perf_counter() - started,
                "usable answer" if reading else "no usable answer")
    return reading
