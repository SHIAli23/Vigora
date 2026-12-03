"""The situation guide in the database: analyses, follow-up questions and answers.

services/guide chooses what to show (no database). This module stores the analyses, sends the
operator's follow-up questions to the person who reported and records the answers.
"""

import json
from datetime import datetime
from typing import Any

from fastapi import status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import OPEN_STATUSES, GuideAnalysis, GuideMessage, GuideQuestion, Incident, Report, User
from app.services import guide
from app.services.incidents import add_event, iso

ANSWER_TEXT_MAX = 200


class GuideError(ValueError):
    """A request that can't be accepted. The message is shown to the user."""

    def __init__(self, message: str, status_code: int = status.HTTP_409_CONFLICT):
        super().__init__(message)
        self.status_code = status_code


# ------------------------------------------------------------- analyses


def incident_text(incident: Incident, db: Session | None = None) -> str:
    """Everything the people who reported wrote about the incident.

    With a session, also what they wrote later in the guide chat: details that come to mind
    after the report count for the situation, the facts and the flags too.
    """
    texts = [report.description for report in incident.reports if report.description]
    if db is not None:
        texts += db.scalars(
            select(GuideMessage.text)
            .where(
                GuideMessage.incident_id == incident.id,
                GuideMessage.role == "citizen",
                GuideMessage.kind.in_(("text", "answer")),
            )
            .order_by(GuideMessage.id)
        ).all()
    return "\n".join(texts)


def incident_answers(db: Session, incident_id: int) -> dict[str, str]:
    """The citizen's answers so far: question key -> option (the newest answer wins)."""
    rows = db.scalars(
        select(GuideQuestion)
        .where(GuideQuestion.incident_id == incident_id, GuideQuestion.answer.is_not(None))
        .order_by(GuideQuestion.answered_at, GuideQuestion.id)
    )
    return {row.key: row.answer for row in rows}


def run_rules(db: Session, incident: Incident, report_id: int | None, now: datetime) -> guide.GuideResult:
    """Analyse the incident with the rules (its texts and the answers so far) and store the result."""
    result = guide.analyse_rules(incident.type, incident_text(incident, db), incident_answers(db, incident.id))
    store(db, incident, report_id, result, now)
    return result


def store(db: Session, incident: Incident, report_id: int | None, result: guide.GuideResult, now: datetime) -> None:
    db.add(
        GuideAnalysis(
            incident_id=incident.id,
            report_id=report_id,
            source=guide.SOURCE_MODEL if result.source == guide.SOURCE_MODEL else guide.SOURCE_RULES,
            situations=json.dumps(list(result.situations)),
            facts=json.dumps(result.facts, ensure_ascii=False),
            missing_questions=json.dumps(list(result.open_questions)),
            summary=result.summary,
            created_at=now,
        )
    )


def latest_analysis(db: Session, incident_id: int, source: str) -> GuideAnalysis | None:
    return db.scalar(
        select(GuideAnalysis)
        .where(GuideAnalysis.incident_id == incident_id, GuideAnalysis.source == source)
        .order_by(GuideAnalysis.created_at.desc(), GuideAnalysis.id.desc())
        .limit(1)
    )


def current_result(db: Session, incident: Incident) -> guide.GuideResult:
    """The latest rules analysis merged with the latest model analysis (if there is one).

    Incidents from before the guide existed have no analysis: they are analysed on the fly.
    """
    answers = incident_answers(db, incident.id)
    rules_row = latest_analysis(db, incident.id, guide.SOURCE_RULES)
    if rules_row is None:
        return guide.analyse_rules(incident.type, incident_text(incident, db), answers)
    rules = guide.build(
        incident.type, json.loads(rules_row.situations), json.loads(rules_row.facts), frozenset(answers)
    )
    model_row = latest_analysis(db, incident.id, guide.SOURCE_MODEL)
    model = None
    # Only a model answer that is newer than the rules' one counts: after a new report or an
    # answer the rules run at once, and the model's view of the old text is out of date.
    if model_row is not None and (model_row.created_at, model_row.id) >= (rules_row.created_at, rules_row.id):
        model = guide.GuideResult(
            source=guide.SOURCE_MODEL,
            situations=tuple(json.loads(model_row.situations)),
            facts=json.loads(model_row.facts),
            flags=(),
            steps=(),
            open_questions=tuple(json.loads(model_row.missing_questions or "[]")),
            summary=model_row.summary,
        )
    return guide.merge(incident.type, rules, model)


# ------------------------------------------------------------- views


def citizen_guide_view(result: guide.GuideResult, language: str = "bg") -> dict[str, Any]:
    """What the person who reported sees right after sending: the situations and the steps."""
    view = guide.result_view(result, language)
    return {"situations": [s["title"] for s in view["situations"]], "steps": view["steps"]}


def question_row_view(row: GuideQuestion, language: str = "bg") -> dict[str, Any]:
    data = guide.guide()
    known = row.key in data.questions
    return {
        "id": row.id,
        "incident_id": row.incident_id,
        "report_id": row.report_id,
        "key": row.key,
        "question": guide.question_text(row.key, language) if known and language != "bg" else row.text,
        "options": guide.answer_options(row.key, language) if known else [],
        "asked_at": iso(row.asked_at),
        "answer": row.answer,
        "answer_label": guide.answer_label(row.answer, language) if row.answer else None,
        "answer_text": row.answer_text,
        "answered_at": iso(row.answered_at),
    }


def guide_view(db: Session, incident: Incident, language: str = "bg") -> dict[str, Any]:
    """The incident's guide for the operator: situations, flags, steps and every question with its status.

    Status of a question: "answered" (the citizen answered), "asked" (sent, no answer yet),
    "known" (the report text already answers it) or "not_asked".
    """
    result = current_result(db, incident)
    view = guide.result_view(result, language)
    rows = list(
        db.scalars(
            select(GuideQuestion)
            .where(GuideQuestion.incident_id == incident.id)
            .order_by(GuideQuestion.asked_at, GuideQuestion.id)
        )
    )
    latest = {row.key: row for row in rows}  # the newest question per key
    keys = list(dict.fromkeys([q for k in result.situations for q in guide._situation(k).questions] + list(latest)))

    questions = []
    for key in keys:
        row = latest.get(key)
        if row is not None and row.answer is not None:
            state = "answered"
        elif row is not None:
            state = "asked"
        elif key in result.facts:
            state = "known"
        else:
            state = "not_asked"
        questions.append(
            {
                "key": key,
                "text": guide.question_text(key, language),
                "options": guide.answer_options(key, language),
                "status": state,
                "known_answer": view["facts"].get(key),
                "asked": question_row_view(row, language) if row is not None else None,
            }
        )
    view["questions"] = questions
    view["incident_id"] = incident.id
    return view


# ------------------------------------------------------------- questions


def ask(
    db: Session, incident: Incident, operator: User, key: str, report_id: int | None, now: datetime
) -> GuideQuestion:
    """Send one question from the list to the person who reported (by default the newest report)."""
    data = guide.guide()
    if key not in data.questions:
        raise GuideError("Няма такъв въпрос в списъка", status.HTTP_422_UNPROCESSABLE_ENTITY)
    if incident.status not in OPEN_STATUSES:
        raise GuideError("Сигналът е приключен")
    if report_id is None:
        report = max(incident.reports, key=lambda r: (r.created_at, r.id))
    else:
        report = next((r for r in incident.reports if r.id == report_id), None)
        if report is None:
            raise GuideError("Този сигнал не е част от случая", status.HTTP_422_UNPROCESSABLE_ENTITY)
    already_open = db.scalar(
        select(GuideQuestion.id).where(
            GuideQuestion.incident_id == incident.id,
            GuideQuestion.key == key,
            GuideQuestion.answer.is_(None),
        )
    )
    if already_open:
        raise GuideError("Този въпрос вече чака отговор")

    text = data.questions[key].text
    row = GuideQuestion(
        incident_id=incident.id,
        report_id=report.id,
        key=key,
        text=text,
        asked_by=operator.id,
        asked_at=now,
        answer_text="",
    )
    db.add(row)
    add_event(incident, f"Въпрос към подателя: {text}", now)
    db.flush()
    return row


def open_questions_for(db: Session, user: User) -> list[GuideQuestion]:
    """The questions waiting for this citizen's answer, oldest first."""
    return list(
        db.scalars(
            select(GuideQuestion)
            .join(Report, GuideQuestion.report_id == Report.id)
            .where(Report.user_id == user.id, GuideQuestion.answer.is_(None))
            .order_by(GuideQuestion.asked_at, GuideQuestion.id)
        )
    )


def answer(db: Session, row: GuideQuestion, user: User, option: str, text: str, now: datetime) -> Incident:
    """Record the citizen's answer, add it to the history and analyse the incident again."""
    data = guide.guide()
    if row.report.user_id != user.id:
        # The same answer as for a question that does not exist: don't reveal other people's questions.
        raise GuideError("Въпросът не е намерен", status.HTTP_404_NOT_FOUND)
    if row.answer is not None:
        raise GuideError("На този въпрос вече е отговорено")
    question = data.questions.get(row.key)
    if question is None or option not in question.options:
        raise GuideError("Невалиден отговор", status.HTTP_422_UNPROCESSABLE_ENTITY)

    row.answer = option
    row.answer_text = " ".join(text.split())[:ANSWER_TEXT_MAX]
    row.answered_at = now
    incident = db.get(Incident, row.incident_id)
    line = f"Отговор: {row.text} – {data.answers[option]}"
    add_event(incident, f"{line}: {row.answer_text}" if row.answer_text else line, now)
    db.flush()
    run_rules(db, incident, row.report_id, now)
    return incident


def push_payload(row: GuideQuestion, language: str = "bg") -> dict[str, Any]:
    """The notification for a citizen whose app is closed: only the question text."""
    known = row.key in guide.guide().questions
    return {
        "title": "Vigora: question from 112" if language == "en" else "Vigora: въпрос от 112",
        "body": guide.question_text(row.key, language) if known and language != "bg" else row.text,
        "url": "/citizen/",
        "tag": f"guide-{row.id}",
    }
