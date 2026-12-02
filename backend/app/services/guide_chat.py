"""The chat behind the situation guide: the person who reported, the assistant and the 112 operator.

Every report has its own chat. Nothing in it is written freely by the assistant: its lines are
fixed texts, the steps of the current guide result and questions from the list
(app/guide/situations_bg.json), chosen by services/guide.

How it goes:
  1. right after a report, open_chat() writes a fixed line, the steps and the first question;
  2. the citizen taps an answer or writes free text; free text is read against the last open
     question (simple yes/no/don't-know words and the list's fact keywords);
  3. an answer is stored as a GuideQuestion row, exactly like an answer to the operator's
     question, so the analysis, the flags and the operator's guide view keep working;
  4. the assistant replies: a short thank you, the new steps when the situation changed, then
     the next question, or a closing line after MAX_AUTO_QUESTIONS questions;
  5. when an answer or the text points to a danger (not breathing, heavy bleeding, fire
     spreading, attacker nearby, people trapped), a notice asks the citizen to call 112 and the
     operators are told at once.

The operator's questions ("Попитай подателя") and free messages appear in the same chat.

When the local language model is on (services/guide_model), it reads free text too: it can fill
an answer the rules missed, add facts and a situation from the list, and give a short
acknowledgement that passed safe_ack. It never writes steps or questions. The citizen waits
for it at most MODEL_WAIT_S; after that the rules' reply goes out and a late danger or new
situation adds one more message (apply_late_reading). Without the model, only the rules read.

The first half of this module is pure (no database), the second half stores the messages.
"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from fastapi import status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import OPEN_STATUSES, GuideMessage, GuideQuestion, Incident, Report, User
from app.services import guide, guide_model, guide_questions
from app.services.guide_questions import GuideError
from app.services.incidents import add_event, iso

# Who wrote a message.
ROLE_ASSISTANT = "assistant"
ROLE_CITIZEN = "citizen"
ROLE_OPERATOR = "operator"
ROLES = (ROLE_ASSISTANT, ROLE_CITIZEN, ROLE_OPERATOR)

# What a message is.
KIND_TEXT = "text"
KIND_STEPS = "steps"
KIND_QUESTION = "question"
KIND_ANSWER = "answer"
KIND_NOTICE = "notice"
KINDS = (KIND_TEXT, KIND_STEPS, KIND_QUESTION, KIND_ANSWER, KIND_NOTICE)

logger = logging.getLogger(__name__)

# The assistant's fixed lines.
OPENING = "Сигналът ви е при 112."
STEPS_INTRO = "Какво да направите сега:"
STEPS_CHANGED = "Ново за ситуацията ви – какво да направите сега:"
ACK_ANSWER = "Благодаря, записах отговора."
ACK_TEXT = "Благодаря, 112 вижда съобщението ви."
CLOSING = "Благодаря. 112 вижда всичко. Ако нещо се промени, пишете тук."
CALL_112 = "Обадете се на 112 веднага, ако още не сте."
# What the operator sees next to a message the model understood.
MODEL_LABEL = "автоматично разбрано"

MAX_AUTO_QUESTIONS = 4  # questions the assistant asks per report
MODEL_WAIT_S = 4.0  # how long the citizen waits for the model before the rules' reply goes out
CITIZEN_TEXT_MAX = 500
OPERATOR_TEXT_MAX = 300

# Flags that need the citizen to call 112 at once and the operators to know right away.
DANGER_FLAGS = ("not_breathing", "heavy_bleeding", "fire_spreading", "attacker_present", "trapped")

# Simple Bulgarian answers. Read like the list's keywords (services/guide.has_keyword): a word
# stem matches the start of a word, a trailing space means the whole word. "Don't know" is
# checked first, because it contains "не".
UNKNOWN_WORDS = ("не знам", "незнам", "не съм сигур", "нямам представа", "може би", "не мога да кажа")
NO_WORDS = ("не ", "няма ", "никой ", "нищо ", "не мисля", "в никакъв случай")
YES_WORDS = ("да ", "има ", "мисля че да", "разбира се", "със сигурност")


# ------------------------------------------------------------- pure: what to write


@dataclass(frozen=True)
class Draft:
    """A message before it is stored."""

    role: str
    kind: str
    text: str
    question_key: str | None = None
    options: list[dict[str, str]] | None = None
    steps: list[str] | None = None


def steps_draft(result: guide.GuideResult, changed: bool = False) -> Draft:
    """The steps of a guide result as one message."""
    return Draft(ROLE_ASSISTANT, KIND_STEPS, STEPS_CHANGED if changed else STEPS_INTRO, steps=list(result.steps))


def question_draft(key: str, role: str = ROLE_ASSISTANT) -> Draft:
    """A question from the list, with its allowed answers as buttons."""
    return Draft(role, KIND_QUESTION, guide.guide().questions[key].text, key, guide.answer_options(key))


def _priority(key: str) -> int:
    """0 for a question whose answer can raise a danger flag, 1 for the rest."""
    flags = guide.guide().flags
    return 0 if any(flags[f].question == key for f in DANGER_FLAGS) else 1


def next_question(result: guide.GuideResult, asked_keys, skip=()) -> str | None:
    """The most important open question that was not asked yet, or None.

    asked_keys: the questions the assistant already asked in this chat. After
    MAX_AUTO_QUESTIONS of them there are no more automatic questions.
    skip: questions waiting for an answer elsewhere (for example, sent by the operator).
    Questions that can raise a danger flag come first; otherwise the guide's order is kept
    (min() returns the first of equal ones).
    """
    asked = set(asked_keys)
    if len(asked) >= MAX_AUTO_QUESTIONS:
        return None
    left = [q for q in result.open_questions if q not in asked and q not in set(skip)]
    return min(left, key=_priority) if left else None


def opening_drafts(result: guide.GuideResult, skip=()) -> list[Draft]:
    """What the assistant writes right after a report: a fixed line, the steps, the first question."""
    drafts = [Draft(ROLE_ASSISTANT, KIND_TEXT, OPENING), steps_draft(result)]
    key = next_question(result, (), skip)
    drafts.append(question_draft(key) if key else Draft(ROLE_ASSISTANT, KIND_TEXT, CLOSING))
    return drafts


def read_answer_rules(question_key: str, text: str) -> str | None:
    """The option a free-text answer means, by the rules, or None when it is not clear.

    1. the question's own keywords from the list ("не диша" -> no for "Човекът диша ли?");
    2. "don't know" words;
    3. yes or no words; when both appear, the answer is not clear.
    Only options the question allows are returned.
    """
    question = guide.guide().questions[question_key]
    normalized = guide.normalize(text)

    def matches(words) -> bool:
        return any(guide.has_keyword(normalized, w) for w in words)

    for option, words in question.known_from_text.items():
        if matches(words):
            return option
    if matches(UNKNOWN_WORDS):
        found = "unknown"
    else:
        yes, no = matches(YES_WORDS), matches(NO_WORDS)
        found = "yes" if yes and not no else "no" if no and not yes else None
    return found if found in question.options else None


def danger_flags(facts: dict[str, str]) -> list[str]:
    """The danger flags that these answers (question key -> option) raise."""
    flags = guide.guide().flags
    return [f for f in DANGER_FLAGS if facts.get(flags[f].question) == flags[f].answer]


def danger_facts_from_text(text: str) -> dict[str, str]:
    """Answers to danger questions that a free text gives by the list's keywords ("кърви силно")."""
    flags = guide.guide().flags
    danger = {(flags[f].question, flags[f].answer) for f in DANGER_FLAGS}
    return {q: o for q, o in guide.facts_from_text(guide.normalize(text)).items() if (q, o) in danger}


def reply_drafts(
    before: guide.GuideResult,
    after: guide.GuideResult,
    understood: bool,
    asked_keys,
    skip=(),
    question_open: bool = False,
    closed: bool = False,
    ack: str | None = None,
) -> list[Draft]:
    """The assistant's reply to a citizen message.

    understood: the message answered a question. question_open: one of the assistant's
    questions still waits for an answer (then no new one is asked). closed: the closing line
    was already written (it is written once). ack: the model's checked acknowledgement, used
    instead of the fixed one.
    """
    drafts = [Draft(ROLE_ASSISTANT, KIND_TEXT, ack or (ACK_ANSWER if understood else ACK_TEXT))]
    if after.steps != before.steps:
        drafts.append(steps_draft(after, changed=True))
    if question_open:
        return drafts
    key = next_question(after, asked_keys, skip)
    if key:
        drafts.append(question_draft(key))
    elif not closed:
        drafts.append(Draft(ROLE_ASSISTANT, KIND_TEXT, CLOSING))
    return drafts


# ------------------------------------------------------------- reading the chat


def report_messages(db: Session, report_id: int) -> list[GuideMessage]:
    return list(
        db.scalars(select(GuideMessage).where(GuideMessage.report_id == report_id).order_by(GuideMessage.id))
    )


def incident_messages(db: Session, incident_id: int) -> list[GuideMessage]:
    return list(
        db.scalars(select(GuideMessage).where(GuideMessage.incident_id == incident_id).order_by(GuideMessage.id))
    )


def open_questions(messages: list[GuideMessage]) -> dict[str, GuideMessage]:
    """Question key -> the newest question message that has no answer after it, oldest key first."""
    waiting: dict[str, GuideMessage] = {}
    for message in messages:
        if message.kind == KIND_QUESTION and message.question_key:
            waiting.pop(message.question_key, None)
            waiting[message.question_key] = message
        elif message.kind == KIND_ANSWER and message.question_key:
            waiting.pop(message.question_key, None)
    return waiting


def assistant_keys(messages: list[GuideMessage]) -> list[str]:
    """The questions the assistant asked in this chat."""
    return [m.question_key for m in messages if m.role == ROLE_ASSISTANT and m.kind == KIND_QUESTION]


def _pending_operator_keys(db: Session, incident_id: int) -> set[str]:
    """Questions the operator sent in this incident that wait for an answer."""
    return set(
        db.scalars(
            select(GuideQuestion.key).where(GuideQuestion.incident_id == incident_id, GuideQuestion.answer.is_(None))
        )
    )


# ------------------------------------------------------------- writing the chat


def _add(db: Session, report: Report, draft: Draft, now: datetime, author_id: int | None = None) -> GuideMessage:
    message = GuideMessage(
        incident_id=report.incident_id,
        report_id=report.id,
        role=draft.role,
        kind=draft.kind,
        text=draft.text[:CITIZEN_TEXT_MAX],
        question_key=draft.question_key,
        options=json.dumps(draft.options, ensure_ascii=False) if draft.options is not None else None,
        steps=json.dumps(draft.steps, ensure_ascii=False) if draft.steps is not None else None,
        author_id=author_id,
        created_at=now,
    )
    db.add(message)
    return message


def open_chat(db: Session, report: Report, result: guide.GuideResult, now: datetime) -> list[GuideMessage]:
    """Start the chat of a new report. No model is needed: everything comes from the result."""
    skip = _pending_operator_keys(db, report.incident_id)
    messages = [_add(db, report, d, now) for d in opening_drafts(result, skip)]
    db.flush()
    return messages


@dataclass
class ChatOutcome:
    """What one citizen message led to.

    pending: the model's reading when it was not ready in MODEL_WAIT_S; the router finishes it
    after the response (finish_late_reading). pending_question: the question it was read against.
    """

    incident: Incident
    messages: list[GuideMessage] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)
    answered: bool = False
    by_model: bool = False
    citizen_message: GuideMessage | None = None
    pending: asyncio.Future | None = None
    pending_question: str | None = None


def _store_answer(
    db: Session, report: Report, user: User, key: str, option: str, text: str, asked_at: datetime, now: datetime
) -> None:
    """Store an answer as a GuideQuestion row, the same way as an answer to the operator's question.

    The operator's open question about the same key gets the answer; otherwise a row is made
    for the assistant's question. asked_by is NOT NULL in that table, so the person who
    reported is used there; the chat message shows that the assistant asked.
    """
    row = db.scalar(
        select(GuideQuestion)
        .where(GuideQuestion.report_id == report.id, GuideQuestion.key == key, GuideQuestion.answer.is_(None))
        .order_by(GuideQuestion.id)
        .limit(1)
    )
    if row is None:
        row = GuideQuestion(
            incident_id=report.incident_id,
            report_id=report.id,
            key=key,
            text=guide.guide().questions[key].text,
            asked_by=report.user_id,
            asked_at=asked_at,
            answer_text="",
        )
        db.add(row)
        db.flush()
    row.report = report
    guide_questions.answer(db, row, user, option, text, now)


def _store_model_situations(db: Session, incident: Incident, report_id: int, situations, now: datetime) -> None:
    """Store the situations the model read from a chat message as a new model analysis.

    The rest (facts, missing questions, summary) is copied from the latest model analysis, so
    only the situations change. Stored after the answers, so it is newer than their rules run.
    """
    latest = guide_questions.latest_analysis(db, incident.id, guide.SOURCE_MODEL)
    guide_questions.store(
        db,
        incident,
        report_id,
        guide.GuideResult(
            source=guide.SOURCE_MODEL,
            situations=tuple(situations),
            facts=json.loads(latest.facts) if latest else {},
            flags=(),
            steps=(),
            open_questions=tuple(json.loads(latest.missing_questions or "[]")) if latest else (),
            summary=latest.summary if latest else "",
        ),
        now,
    )
    db.flush()  # the session doesn't flush by itself, and current_result reads it next


def _danger(db: Session, report: Report, incident: Incident, flags: list[str], messages, now: datetime) -> list[GuideMessage]:
    """The notice to call 112 (once per chat) and a history line for the operators."""
    if not flags:
        return []
    labels = ", ".join(guide.guide().flags[f].label for f in flags)
    add_event(incident, f"Опасност по думите на подателя: {labels}", now)
    if any(m.kind == KIND_NOTICE for m in messages):
        return []
    return [_add(db, report, Draft(ROLE_ASSISTANT, KIND_NOTICE, CALL_112), now)]


async def read_with_model(
    incident_type: str, question_key: str | None, text: str, known: dict[str, str]
) -> tuple[guide_model.ChatReading | None, asyncio.Future | None]:
    """Run interpret_reply in a worker thread and wait at most MODEL_WAIT_S for it.

    Returns (reading, None) when it was ready in time, (None, the running work) when it was
    not, and (None, None) when it failed.
    """
    loop = asyncio.get_running_loop()
    work = loop.run_in_executor(None, guide_model.interpret_reply, incident_type, question_key, text, known)
    try:
        return await asyncio.wait_for(asyncio.shield(work), MODEL_WAIT_S), None
    except TimeoutError:
        return None, work
    except Exception:  # noqa: BLE001 - the model is optional; the rules' reply goes out
        logger.exception("Guide model could not read a chat message")
        return None, None


def _model_facts(reading, question_key: str | None, before: guide.GuideResult, known: dict[str, str]) -> dict[str, str]:
    """The model's facts that may be stored: danger facts that differ from what is known, and
    other facts nobody gave yet (the citizen's answers and the report text always win)."""
    danger = {(guide.guide().flags[f].question, guide.guide().flags[f].answer) for f in DANGER_FLAGS}
    facts = {}
    for key, value in reading.facts.items():
        if key == question_key:
            continue
        if (key, value) in danger and known.get(key) != value:
            facts[key] = value
        elif key not in known and key not in before.facts:
            facts[key] = value
    return facts


async def handle_citizen_message(
    db: Session,
    report: Report,
    user: User,
    now: datetime,
    question_key: str | None = None,
    option: str | None = None,
    text: str | None = None,
) -> ChatOutcome:
    """A tap on an answer (question_key + option) or free text from the person who reported.

    Free text is read by the rules. When the model is on, it reads the text too (in a worker
    thread): ready within MODEL_WAIT_S, it can fill an answer the rules missed, add facts and a
    situation, and give the acknowledgement; later than that, the rules' reply goes out at once
    and outcome.pending carries the model's work for finish_late_reading.
    """
    if report.user_id != user.id:
        raise GuideError("Сигналът не е намерен", status.HTTP_404_NOT_FOUND)
    incident = report.incident
    if incident.status not in OPEN_STATUSES:
        raise GuideError("Сигналът е приключен")

    history = report_messages(db, report.id)
    waiting = open_questions(history)
    before = guide_questions.current_result(db, incident)
    known = guide_questions.incident_answers(db, incident.id)
    data = guide.guide()
    outcome = ChatOutcome(incident=incident)
    reading = None

    # 1. What the message says.
    if question_key is not None:
        asked = waiting.get(question_key)
        if asked is None:
            raise GuideError("Този въпрос не чака отговор")
        if option not in data.questions[question_key].options:
            raise GuideError("Невалиден отговор", status.HTTP_422_UNPROCESSABLE_ENTITY)
        words = ""
        citizen = Draft(ROLE_CITIZEN, KIND_ANSWER, data.answers[option], question_key)
    else:
        words = " ".join((text or "").split())[:CITIZEN_TEXT_MAX]
        asked = list(waiting.values())[-1] if waiting else None  # the last open question
        asked_key = asked.question_key if asked else None
        if guide_model.is_available():
            reading, outcome.pending = await read_with_model(incident.type, asked_key, words, before.facts)
            outcome.pending_question = asked_key
        option = read_answer_rules(asked_key, words) if asked else None
        if option is None and reading is not None and reading.answer:
            option, outcome.by_model = reading.answer, True
        question_key = asked_key if option else None
        citizen = Draft(ROLE_CITIZEN, KIND_ANSWER if option else KIND_TEXT, words, question_key)

    outcome.answered = option is not None
    outcome.citizen_message = _add(db, report, citizen, now, user.id)
    outcome.messages.append(outcome.citizen_message)

    # 2. Store the answers: the one to the question, danger facts the text gives, the model's facts.
    facts: dict[str, str] = {}
    if option is not None:
        _store_answer(db, report, user, question_key, option, words, asked.created_at, now)
        facts[question_key] = option
    if words:
        for key, value in danger_facts_from_text(words).items():
            if key not in facts and known.get(key) != value:
                facts[key] = value
        if reading is not None:
            extra = {k: v for k, v in _model_facts(reading, question_key, before, known).items() if k not in facts}
            outcome.by_model |= bool(extra)
            facts |= extra
        for key, value in facts.items():
            if key != question_key:
                _store_answer(db, report, user, key, value, words, now, now)
    if reading is not None and set(reading.situations) - set(before.situations):
        _store_model_situations(db, incident, report.id, reading.situations, now)
        outcome.by_model = True
    if outcome.by_model:
        outcome.citizen_message.understood_by = guide.SOURCE_MODEL

    # 3. Danger first, then the assistant's reply.
    outcome.flags = danger_flags(facts)
    outcome.messages += _danger(db, report, incident, outcome.flags, history, now)

    after = guide_questions.current_result(db, incident)
    history = history + outcome.messages
    still_waiting = open_questions(history)
    ack = reading.ack if reading is not None else None
    drafts = reply_drafts(
        before,
        after,
        understood=outcome.answered,
        asked_keys=assistant_keys(history),
        skip=_pending_operator_keys(db, incident.id) | set(still_waiting),
        question_open=any(m.role == ROLE_ASSISTANT for m in still_waiting.values()),
        closed=any(m.role == ROLE_ASSISTANT and m.text == CLOSING for m in history),
        ack=ack,
    )
    for draft in drafts:
        message = _add(db, report, draft, now)
        if ack is not None and draft.text == ack:
            message.understood_by = guide.SOURCE_MODEL  # the model's own sentence
        outcome.messages.append(message)
    db.flush()
    return outcome


def apply_late_reading(
    db: Session,
    report: Report,
    citizen_message_id: int,
    question_key: str | None,
    reading: guide_model.ChatReading,
    now: datetime,
) -> ChatOutcome:
    """Use the model's reading that came after the rules' reply was already sent.

    Only what is new and matters is used: danger facts and new situations. Then one more
    assistant message: the notice to call 112 (when a danger is new and the chat has none
    yet), otherwise the new steps when they changed. Nothing new, no message.
    """
    incident = report.incident
    outcome = ChatOutcome(incident=incident)
    if incident.status not in OPEN_STATUSES:
        return outcome
    user = report.user
    before = guide_questions.current_result(db, incident)
    known = guide_questions.incident_answers(db, incident.id)
    history = report_messages(db, report.id)
    citizen = db.get(GuideMessage, citizen_message_id)

    flags = guide.guide().flags
    danger = {(flags[f].question, flags[f].answer) for f in DANGER_FLAGS}
    found = dict(reading.facts)
    if reading.answer and question_key:
        found[question_key] = reading.answer
    facts = {k: v for k, v in found.items() if (k, v) in danger and known.get(k) != v}
    waiting = open_questions(history)
    for key, value in facts.items():
        asked = waiting.get(key)
        _store_answer(db, report, user, key, value, citizen.text, asked.created_at if asked else now, now)
        if asked is not None and citizen.kind == KIND_TEXT and citizen.question_key is None:
            citizen.kind, citizen.question_key = KIND_ANSWER, key  # it answered that question after all
    new_situations = set(reading.situations) - set(before.situations)
    if new_situations:
        _store_model_situations(db, incident, report.id, reading.situations, now)
    if not facts and not new_situations:
        return outcome

    citizen.understood_by = guide.SOURCE_MODEL
    outcome.by_model = outcome.answered = True
    outcome.flags = danger_flags(facts)
    outcome.messages = _danger(db, report, incident, outcome.flags, history, now)
    after = guide_questions.current_result(db, incident)
    if not outcome.messages and after.steps != before.steps:
        outcome.messages = [_add(db, report, steps_draft(after, changed=True), now)]
    for message in outcome.messages:
        message.understood_by = guide.SOURCE_MODEL
    db.flush()
    return outcome


def answer_from_old_client(db: Session, row: GuideQuestion, now: datetime) -> tuple[list[GuideMessage], list[str]]:
    """An answer sent through POST /api/guide/questions/{id}: shown in the chat too.

    Returns the new messages and the danger flags the answer raises.
    """
    report = row.report
    label = guide.guide().answers.get(row.answer, row.answer)
    words = f"{label}: {row.answer_text}" if row.answer_text else label
    history = report_messages(db, report.id)
    messages = [_add(db, report, Draft(ROLE_CITIZEN, KIND_ANSWER, words, row.key), now, report.user_id)]
    flags = danger_flags({row.key: row.answer})
    messages += _danger(db, report, db.get(Incident, row.incident_id), flags, history, now)
    db.flush()
    return messages, flags


def operator_question(db: Session, row: GuideQuestion, now: datetime) -> GuideMessage:
    """The operator's question ("Попитай подателя") as a chat message."""
    message = _add(db, row.report, question_draft(row.key, ROLE_OPERATOR), now, row.asked_by)
    db.flush()
    return message


def operator_text(db: Session, incident: Incident, report_id: int, operator: User, text: str, now: datetime) -> GuideMessage:
    """A free message from the operator to the person who sent one report of the incident."""
    if incident.status not in OPEN_STATUSES:
        raise GuideError("Сигналът е приключен")
    report = next((r for r in incident.reports if r.id == report_id), None)
    if report is None:
        raise GuideError("Този сигнал не е част от случая", status.HTTP_422_UNPROCESSABLE_ENTITY)
    words = " ".join(text.split())[:OPERATOR_TEXT_MAX]
    if not words:
        raise GuideError("Празно съобщение", status.HTTP_422_UNPROCESSABLE_ENTITY)
    message = _add(db, report, Draft(ROLE_OPERATOR, KIND_TEXT, words), now, operator.id)
    add_event(incident, f"Съобщение до подателя: {words}", now)
    db.flush()
    return message


# ------------------------------------------------------------- views


def message_view(message: GuideMessage, waiting: dict[str, GuideMessage] | None = None) -> dict[str, Any]:
    """One message as JSON. waiting (from open_questions) marks which questions still wait."""
    view = {
        "id": message.id,
        "incident_id": message.incident_id,
        "report_id": message.report_id,
        "role": message.role,
        "kind": message.kind,
        "text": message.text,
        "question_key": message.question_key,
        "options": json.loads(message.options) if message.options else None,
        "steps": json.loads(message.steps) if message.steps else None,
        "created_at": iso(message.created_at),
    }
    if message.kind == KIND_QUESTION and waiting is not None:
        view["waiting"] = waiting.get(message.question_key) is message
    return view


def operator_message_view(message: GuideMessage, waiting: dict[str, GuideMessage] | None = None) -> dict[str, Any]:
    """One message for the operator: also who wrote it and whether the model understood it."""
    by_model = message.understood_by == guide.SOURCE_MODEL
    return message_view(message, waiting) | {
        "author_id": message.author_id,
        "understood_by": message.understood_by,
        "understood_label": MODEL_LABEL if by_model else None,
    }


def citizen_chat_view(db: Session, report: Report) -> dict[str, Any]:
    """The chat of one report, for the person who sent it."""
    messages = report_messages(db, report.id)
    waiting = open_questions(messages)
    return {
        "report_id": report.id,
        "incident_id": report.incident_id,
        "messages": [message_view(m, waiting) for m in messages],
    }


def operator_chat_view(db: Session, incident: Incident) -> dict[str, Any]:
    """All chats of an incident, for the operator. Each message carries its report."""
    messages = incident_messages(db, incident.id)
    by_report: dict[int, list[GuideMessage]] = {}
    for m in messages:
        by_report.setdefault(m.report_id, []).append(m)
    waiting = {rid: open_questions(ms) for rid, ms in by_report.items()}
    numbers = {r.id: n for n, r in enumerate(incident.reports, start=1)}
    views = []
    for m in messages:
        view = operator_message_view(m, waiting[m.report_id])
        view["report_number"] = numbers.get(m.report_id)
        views.append(view)
    return {
        "incident_id": incident.id,
        "reports": [{"id": r.id, "number": numbers[r.id]} for r in incident.reports],
        "messages": views,
    }
