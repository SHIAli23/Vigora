"""The situation guide: short steps for the citizen and follow-up questions for the operator.

Everything shown comes from a fixed list we write ourselves (app/guide/situations_bg.json); this
module only chooses from it. The list is loaded and checked once, at startup.

English: app/guide/situations_en.json holds the same texts in English, by key. Its steps are in
the same order as the Bulgarian ones, so an English step is always the translation of a checked
step; it is checked against the Bulgarian list at startup too. A missing English text falls back
to Bulgarian. The analysis itself works on keys and Bulgarian texts; the language is applied
only in the views (result_view, answer_options, the *_text helpers).

How a report is analysed (analyse_rules, no database):
  1. the text is lower-cased and every keyword (a word stem) is looked for at the start of a word;
  2. the situations of the report's incident type whose keywords appear are chosen; when none
     does, the type's fallback situation is used;
  3. facts (answers to the follow-up questions) come from the text ("не диша" -> breathing: no)
     and from what the citizen answered; the citizen's answers win;
  4. a flag ("Възможно не диша") is raised when its fact holds;
  5. the steps of the chosen situations are shown, and their questions that are not answered yet
     can be sent by the operator.

A second analyser (a language model) can plug in later through the GuideAnalyser interface;
merge() keeps only the situation and question keys that exist in the list, so it can never add
its own steps or questions.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, replace
from functools import cache
from pathlib import Path
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from app.rules import INCIDENT_TYPES

GUIDE_FILE = Path(__file__).resolve().parents[1] / "guide" / "situations_bg.json"
GUIDE_EN_FILE = GUIDE_FILE.with_name("situations_en.json")

SOURCE_RULES = "rules"
SOURCE_MODEL = "model"
SOURCES = (SOURCE_RULES, SOURCE_MODEL)
# What the operator sees as the source of the analysis.
SOURCE_LABELS = {SOURCE_RULES: "по ключови думи", SOURCE_MODEL: "автоматичен анализ"}
SOURCE_LABELS_EN = {SOURCE_RULES: "by keywords", SOURCE_MODEL: "automatic analysis"}


class GuideDataError(ValueError):
    """The situation list is broken. The message says what and where."""


# ------------------------------------------------------------- the list


class _Strict(BaseModel):
    # An unknown key in the JSON is an error, so a typo can't silently be ignored.
    model_config = ConfigDict(extra="forbid", frozen=True)


class Question(_Strict):
    text: str = Field(min_length=3)
    options: list[str] = Field(min_length=2)
    # Answers that can be read from the report text: option -> keywords.
    known_from_text: dict[str, list[str]] = {}


class Flag(_Strict):
    label: str = Field(min_length=3)
    question: str
    answer: str


class Situation(_Strict):
    key: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    title: str = Field(min_length=3)
    incident_types: list[str] = Field(min_length=1)
    fallback: bool = False
    steps: list[str] = Field(min_length=3, max_length=4)
    questions: list[str] = Field(min_length=2, max_length=4)
    flags: list[str] = []
    keywords: list[str] = []
    source: str = Field(min_length=3)


class GuideData(_Strict):
    version: int
    about: str = ""
    max_steps: int = Field(ge=3)
    always_steps: list[str]
    answers: dict[str, str] = Field(min_length=2)
    questions: dict[str, Question]
    flags: dict[str, Flag]
    situations: list[Situation] = Field(min_length=1)

    @model_validator(mode="after")
    def _check_references(self) -> GuideData:
        """Everything a situation, question or flag refers to must exist."""
        errors = []
        keys = [s.key for s in self.situations]
        errors += [f"situation '{k}' appears twice" for k in sorted({k for k in keys if keys.count(k) > 1})]
        for qkey, q in self.questions.items():
            errors += [f"question '{qkey}': unknown option '{o}'" for o in q.options if o not in self.answers]
            for option, words in q.known_from_text.items():
                if option not in q.options:
                    errors.append(f"question '{qkey}': known_from_text uses '{option}', not one of its options")
                errors += _keyword_errors(f"question '{qkey}'", words)
        for fkey, f in self.flags.items():
            if f.question not in self.questions:
                errors.append(f"flag '{fkey}': unknown question '{f.question}'")
            elif f.answer not in self.questions[f.question].options:
                errors.append(f"flag '{fkey}': '{f.answer}' is not an option of question '{f.question}'")
        for s in self.situations:
            where = f"situation '{s.key}'"
            errors += [f"{where}: unknown incident type '{t}'" for t in s.incident_types if t not in INCIDENT_TYPES]
            errors += [f"{where}: unknown question '{q}'" for q in s.questions if q not in self.questions]
            errors += [f"{where}: unknown flag '{f}'" for f in s.flags if f not in self.flags]
            errors += _keyword_errors(where, s.keywords)
            if not s.fallback and not s.keywords:
                errors.append(f"{where}: needs keywords (only a fallback can have none)")
        for type_key in INCIDENT_TYPES:
            fallbacks = [s.key for s in self.situations if s.fallback and type_key in s.incident_types]
            if len(fallbacks) != 1:
                errors.append(f"incident type '{type_key}' needs exactly one fallback situation, has {fallbacks}")
        if errors:
            raise ValueError("; ".join(errors))
        return self


def _keyword_errors(where: str, words: list[str]) -> list[str]:
    return [f"{where}: keyword '{w}' must be non-empty and lower-case" for w in words if not w.strip() or w != w.lower()]


def load_guide(path: Path = GUIDE_FILE) -> GuideData:
    """Read and check the list. Any problem raises GuideDataError with a clear message."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise GuideDataError(f"{path.name}: file not found ({path})") from error
    except json.JSONDecodeError as error:
        raise GuideDataError(f"{path.name}: not valid JSON (line {error.lineno}: {error.msg})") from error
    try:
        return GuideData.model_validate(raw)
    except ValidationError as error:
        problems = []
        for e in error.errors():
            place = ".".join(str(p) for p in e["loc"]) or "top level"
            problems.append(f"{place}: {e['msg']}")
        raise GuideDataError(f"{path.name}: " + "; ".join(problems)) from error


@cache
def guide() -> GuideData:
    """The list, loaded once (app.main loads it at startup, so a broken file stops the server)."""
    return load_guide()


# ------------------------------------------------------------- English


class SituationText(_Strict):
    title: str | None = Field(default=None, min_length=3)
    steps: list[str] | None = None


class GuideTranslation(_Strict):
    """The English texts of the list, by key. Everything is optional: a missing text is Bulgarian."""

    version: int
    language: Literal["en"]
    about: str = ""
    always_steps: list[str] | None = None
    answers: dict[str, str] = {}
    questions: dict[str, str] = {}
    flags: dict[str, str] = {}
    situations: dict[str, SituationText] = {}


def translation_errors(text: GuideTranslation, data: GuideData) -> list[str]:
    """What in the English file does not fit the Bulgarian list."""
    errors = []
    situations = {s.key: s for s in data.situations}
    for group, known, given in (
        ("answer", data.answers, text.answers),
        ("question", data.questions, text.questions),
        ("flag", data.flags, text.flags),
        ("situation", situations, text.situations),
    ):
        errors += [f"unknown {group} '{k}'" for k in given if k not in known]
    texts = list(text.answers.values()) + list(text.questions.values()) + list(text.flags.values())
    for key, item in text.situations.items():
        if item.steps is not None and key in situations:
            if len(item.steps) != len(situations[key].steps):
                errors.append(
                    f"situation '{key}': {len(item.steps)} steps, the Bulgarian list has {len(situations[key].steps)}"
                )
            texts += item.steps
    if text.always_steps is not None:
        if len(text.always_steps) != len(data.always_steps):
            errors.append(f"always_steps: {len(text.always_steps)} steps, the Bulgarian list has {len(data.always_steps)}")
        texts += text.always_steps
    if any(not t.strip() for t in texts):
        errors.append("empty text")
    return errors


def load_translation(path: Path = GUIDE_EN_FILE, data: GuideData | None = None) -> GuideTranslation:
    """Read the English file and check it against the Bulgarian list. A missing file is no English."""
    if not path.exists():
        return GuideTranslation(version=1, language="en")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise GuideDataError(f"{path.name}: not valid JSON (line {error.lineno}: {error.msg})") from error
    try:
        text = GuideTranslation.model_validate(raw)
    except ValidationError as error:
        problems = [f"{'.'.join(str(p) for p in e['loc']) or 'top level'}: {e['msg']}" for e in error.errors()]
        raise GuideDataError(f"{path.name}: " + "; ".join(problems)) from error
    errors = translation_errors(text, data or guide())
    if errors:
        raise GuideDataError(f"{path.name}: " + "; ".join(errors))
    return text


@cache
def translation() -> GuideTranslation:
    """The English texts, loaded once (at startup, next to the list)."""
    return load_translation()


@cache
def _english_steps() -> dict[str, str]:
    """Bulgarian step -> its English translation, from the steps at the same place."""
    data, text = guide(), translation()
    pairs = []
    if text.always_steps is not None:
        pairs += zip(data.always_steps, text.always_steps)
    for s in data.situations:
        item = text.situations.get(s.key)
        if item is not None and item.steps is not None:
            pairs += zip(s.steps, item.steps)
    result: dict[str, str] = {}
    for bg, en in pairs:
        result.setdefault(bg, en)
    return result


def step_text(step: str, language: str = "bg") -> str:
    return _english_steps().get(step, step) if language == "en" else step


def question_text(key: str, language: str = "bg") -> str:
    data = guide()
    bg = data.questions[key].text if key in data.questions else key
    return translation().questions.get(key, bg) if language == "en" else bg


def answer_label(option: str, language: str = "bg") -> str:
    bg = guide().answers.get(option, option)
    return translation().answers.get(option, bg) if language == "en" else bg


def flag_label(key: str, language: str = "bg") -> str:
    data = guide()
    bg = data.flags[key].label if key in data.flags else key
    return translation().flags.get(key, bg) if language == "en" else bg


def situation_title(key: str, language: str = "bg") -> str:
    situation = _situation(key)
    bg = situation.title if situation else key
    if language != "en":
        return bg
    item = translation().situations.get(key)
    return item.title if item is not None and item.title else bg


def summary_text(result: GuideResult, language: str = "bg") -> str:
    """The summary; in English it is built again from the titles and flags (the model writes Bulgarian)."""
    if language != "en":
        return result.summary
    summary = ", ".join(situation_title(k, "en") for k in result.situations)
    if result.flags:
        summary += ". Important: " + ", ".join(flag_label(k, "en") for k in result.flags)
    return summary


# ------------------------------------------------------------- matching


def normalize(text: str) -> str:
    """Lower case, letters and digits only, single spaces, with a space at both ends."""
    return " " + " ".join(re.sub(r"[^\w]+", " ", text.lower()).split()) + " "


def has_keyword(normalized_text: str, keyword: str) -> bool:
    """A keyword matches the start of a word; with a space at its end, only the whole word."""
    word = " ".join(keyword.lower().split())
    return (" " + word + (" " if keyword.endswith(" ") else "")) in normalized_text


# ------------------------------------------------------------- the result


@dataclass(frozen=True)
class GuideResult:
    source: str  # "rules", "model" or "rules+model"
    situations: tuple[str, ...]  # situation keys, in list order
    facts: dict[str, str]  # question key -> option key
    flags: tuple[str, ...]  # flag keys that hold
    steps: tuple[str, ...]  # what the citizen sees
    open_questions: tuple[str, ...]  # question keys not answered yet
    summary: str = ""
    answered: frozenset[str] = field(default_factory=frozenset)  # facts that came from the citizen


def build(
    incident_type: str,
    situation_keys,
    facts: dict[str, str],
    answered: frozenset[str] = frozenset(),
    source: str = SOURCE_RULES,
) -> GuideResult:
    """Flags, steps, open questions and a summary for chosen situations and known facts."""
    data = guide()
    chosen = [s for s in data.situations if s.key in set(situation_keys)]
    if not chosen:
        chosen = [s for s in data.situations if s.fallback and incident_type in s.incident_types]

    # A flag is checked when a chosen situation lists it, or when the citizen answered its question.
    candidates = [f for s in chosen for f in s.flags]
    candidates += [k for k, f in data.flags.items() if f.question in answered]
    flags = tuple(dict.fromkeys(k for k in candidates if facts.get(data.flags[k].question) == data.flags[k].answer))

    steps = list(dict.fromkeys(step for s in chosen for step in s.steps))[: data.max_steps]
    steps += [step for step in data.always_steps if step not in steps]
    questions = dict.fromkeys(q for s in chosen for q in s.questions)
    open_questions = tuple(q for q in questions if q not in facts)

    summary = ", ".join(s.title for s in chosen)
    if flags:
        summary += ". Важно: " + ", ".join(data.flags[k].label for k in flags)
    return GuideResult(
        source=source,
        situations=tuple(s.key for s in chosen),
        facts=dict(facts),
        flags=flags,
        steps=tuple(steps),
        open_questions=open_questions,
        summary=summary,
        answered=frozenset(answered),
    )


def facts_from_text(normalized_text: str) -> dict[str, str]:
    """Answers that the text already gives ("не диша" -> breathing: no). The first option that matches wins."""
    facts = {}
    for qkey, question in guide().questions.items():
        for option, words in question.known_from_text.items():
            if any(has_keyword(normalized_text, w) for w in words):
                facts[qkey] = option
                break
    return facts


def analyse_rules(incident_type: str, text: str, answers: dict[str, str] | None = None) -> GuideResult:
    """Choose situations, facts, flags, steps and open questions for a report. Pure function."""
    answers = answers or {}
    normalized = normalize(text)
    situations = [
        s.key
        for s in guide().situations
        if incident_type in s.incident_types
        and not s.fallback
        and any(has_keyword(normalized, w) for w in s.keywords)
    ]
    facts = facts_from_text(normalized) | answers  # what the citizen answered wins
    return build(incident_type, situations, facts, frozenset(answers), SOURCE_RULES)


# ------------------------------------------------------------- a second analyser


class GuideAnalyser(Protocol):
    """A second way to analyse a report (the language model in the next step).

    It gets the same input as analyse_rules and returns a GuideResult with source "model", or
    None when it has nothing to say. Its situations and facts are only suggestions: merge()
    keeps the ones that exist in the list, and the steps always come from the list.
    """

    source: str

    def analyse(self, incident_type: str, text: str, answers: dict[str, str]) -> GuideResult | None: ...


def merge(incident_type: str, rules: GuideResult, model: GuideResult | None) -> GuideResult:
    """The rules' result combined with the model's, limited to keys that exist in the list.

    - situations: the model wins when it gives a valid, specific situation of this incident type
      (at most two); otherwise the rules' situations stay;
    - facts: the model may fill in questions the rules don't know yet, with allowed options only;
      the citizen's answers and the rules' facts always win;
    - flags: from both;
    - open questions: the model's missing questions first, then the chosen situations' ones;
    - summary: the model's sentence when it gave one.
    Steps always come from the list, for the chosen situations.
    """
    if model is None:
        return rules
    data = guide()
    valid = [
        k
        for k in dict.fromkeys(model.situations)
        if (s := _situation(k)) is not None and incident_type in s.incident_types and not s.fallback
    ][:2]
    situations = valid or list(rules.situations)

    facts = dict(rules.facts)
    for qkey, option in model.facts.items():
        question = data.questions.get(qkey)
        if question is not None and option in question.options and qkey not in facts:
            facts[qkey] = option

    merged = build(incident_type, situations, facts, rules.answered, f"{SOURCE_RULES}+{SOURCE_MODEL}")
    missing = [q for q in model.open_questions if q in data.questions and q not in facts]
    return replace(
        merged,
        flags=tuple(dict.fromkeys(rules.flags + merged.flags)),
        open_questions=tuple(dict.fromkeys(missing + list(merged.open_questions))),
        summary=model.summary or merged.summary,
    )


def _situation(key: str) -> Situation | None:
    return next((s for s in guide().situations if s.key == key), None)


# ------------------------------------------------------------- views


def answer_options(question_key: str, language: str = "bg") -> list[dict[str, str]]:
    data = guide()
    return [{"key": o, "label": answer_label(o, language)} for o in data.questions[question_key].options]


def result_view(result: GuideResult, language: str = "bg") -> dict:
    """The analysis as JSON for the API (labels from the list, in the reader's language)."""
    labels = SOURCE_LABELS_EN if language == "en" else SOURCE_LABELS
    return {
        "source": result.source,
        "source_label": labels[SOURCE_MODEL if SOURCE_MODEL in result.source else SOURCE_RULES],
        "situations": [{"key": k, "title": situation_title(k, language)} for k in result.situations if _situation(k)],
        "flags": [{"key": k, "label": flag_label(k, language)} for k in result.flags],
        "steps": [step_text(step, language) for step in result.steps],
        "facts": {k: {"answer": v, "label": answer_label(v, language)} for k, v in result.facts.items()},
        "open_questions": list(result.open_questions),
        "summary": summary_text(result, language),
    }
