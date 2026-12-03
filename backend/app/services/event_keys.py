"""A key and values for each history line, so the clients can show it in any language.

History lines are stored as Bulgarian text (incident_events). Their wording is fixed and written
only by the backend (services/incidents, routers/reports, routers/witness, the guide), so it is
read back here into {"key", "params"}. What people wrote (a message, an answer's text) and what
the photo model wrote stays in params as it is and is never translated. An unknown line is
"other" with the whole text.
"""

from __future__ import annotations

import re
from typing import Any

from app.rules import INCIDENT_TYPES

WITNESS_ANSWERS = {"потвърди": "yes", "не вижда нищо": "no", "не вижда оттам": "unsure", "отговори": ""}
# The words of a guide answer ("Отговор: <question> – да") -> the option key.
GUIDE_ANSWERS = {"да": "yes", "не": "no", "не знам": "unknown"}

_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"^Нов сигнал: (?P<label>.+)$"), "report"),
    (re.compile(r"^Повторен сигнал от същия човек"), "repeat"),
    (re.compile(r"^Обединен дублиран сигнал \(общо (?P<count>\d+) подателя\)$"), "merged"),
    (re.compile(r"^Обединен сигнал$"), "mergedPlain"),
    (re.compile(r"^Изпратен въпрос до (?P<count>\d+) (?:човек|души) наблизо$"), "witnessAsked"),
    (re.compile(r"^Свидетел на (?P<distance>\d+) м (?P<what>.+)$"), "witnessAnswer"),
    (re.compile(r"^Въпрос към подателя: (?P<question>.+)$"), "guideQuestion"),
    (re.compile(r"^Отговор: (?P<question>.+?) – (?P<answer>не знам|да|не)(?:: (?P<text>.*))?$"), "guideAnswer"),
    (re.compile(r"^Въпрос от подателя: (?P<text>.+)$"), "citizenQuestion"),
    (re.compile(r"^Съобщение до подателя: (?P<text>.+)$"), "operatorMessage"),
    (re.compile(r"^Опасност по думите на подателя: (?P<flags>.+)$"), "danger"),
    (re.compile(r"^Проверка на снимката: (?P<text>.+)$"), "photoCheck"),
    (re.compile(r"^Назначен: (?P<team>.+)$"), "assigned"),
    (re.compile(r"^Приключен от оператор$"), "resolved"),
    (re.compile(r"^Маркиран като фалшив сигнал$"), "falseReport"),
]


def _status_keys() -> dict[str, str]:
    from app.services.incidents import STATUS_LABELS  # imported here: incidents imports this module

    return {label.lower(): key for key, label in STATUS_LABELS.items()}


def describe(text: str, team_names: list[str] | None = None) -> dict[str, Any]:
    """{"key", "params"} for one history line."""
    for pattern, key in _PATTERNS:
        match = pattern.match(text)
        if match is None:
            continue
        found = match.groupdict()
        if key == "report":
            type_key = next((k for k, t in INCIDENT_TYPES.items() if t.label == found["label"]), None)
            return {"key": key, "params": {"type": type_key, "label": found["label"]}}
        if key in ("merged", "witnessAsked"):
            return {"key": key, "params": {"count": int(found["count"])}}
        if key == "witnessAnswer":
            if found["what"] not in WITNESS_ANSWERS:
                break
            return {"key": key, "params": {"distance": int(found["distance"]), "answer": WITNESS_ANSWERS[found["what"]]}}
        if key == "guideAnswer":
            params = {"question": found["question"], "answer": GUIDE_ANSWERS[found["answer"]], "text": found["text"] or ""}
            return {"key": key, "params": params}
        return {"key": key, "params": found}
    statuses = _status_keys()
    for name in sorted(team_names or [], key=len, reverse=True):  # "Линейка 10" before "Линейка 1"
        if text.startswith(f"{name}: "):
            status = statuses.get(text.removeprefix(f"{name}: "))
            if status is not None:
                return {"key": "teamStatus", "params": {"team": name, "status": status}}
    return {"key": "other", "params": {"text": text}}


def localize(event: dict[str, Any], language: str) -> dict[str, Any]:
    """Our own Bulgarian words inside the params (a question from the guide list, flag labels) in
    the reader's language. People's words stay as they are."""
    if language == "bg":
        return event
    from app.services import guide  # the guide list is loaded at startup

    data = guide.guide()
    params = dict(event["params"])
    if "question" in params:
        key = next((k for k, q in data.questions.items() if q.text == params["question"]), None)
        if key is not None:
            params["question"] = guide.question_text(key, language)
    if event["key"] == "danger":
        by_label = {f.label: k for k, f in data.flags.items()}
        words = params["flags"].split(", ")
        if all(w in by_label for w in words):
            params["flags"] = ", ".join(guide.flag_label(by_label[w], language) for w in words)
        else:
            params["flags"] = None  # "sounds life-threatening" (the model's reading), said by the client
    return {"key": event["key"], "params": params}
