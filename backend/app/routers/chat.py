"""The chat behind the situation guide: the citizen's own chat per report and the operator's view."""

import asyncio
import logging

from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app import notify
from app.config import settings
from app.database import SessionLocal, get_db, utcnow
from app.deps import require_role
from app.models import CITIZEN, OPERATOR, Incident, Report, User
from app.schemas import ChatIn, OperatorChatIn
from app.services import guide_chat, guide_model, guide_questions
from app.services.guide_analysis import analyze_with_model
from app.services.guide_questions import GuideError
from app.services.ratelimit import RateLimiter

router = APIRouter(prefix="/api", tags=["chat"])
logger = logging.getLogger(__name__)

# Taps on answers count too, so a script can't flood the operators.
limiter = RateLimiter(settings.chat_limit_count, settings.chat_limit_minutes)


def _own_report(db: Session, report_id: int, user: User) -> Report:
    """The citizen's own report. Someone else's report looks like one that does not exist."""
    report = db.get(Report, report_id)
    if report is None or report.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Сигналът не е намерен")
    return report


# ------------------------------------------------------------- citizen


@router.get("/reports/{report_id}/chat")
def my_chat(
    report_id: int,
    user: User = Depends(require_role(CITIZEN)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """The chat of one of my reports."""
    return guide_chat.citizen_chat_view(db, _own_report(db, report_id, user))


@router.post("/reports/{report_id}/chat")
async def write_in_my_chat(
    report_id: int,
    body: ChatIn,
    background: BackgroundTasks,
    user: User = Depends(require_role(CITIZEN)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Tap an answer ({"question_key", "option"}) or write free text ({"text"})."""
    report = _own_report(db, report_id, user)
    now = utcnow()
    if not limiter.allow(user.id, now):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Твърде много съобщения. Опитайте след малко.")
    try:
        outcome = await guide_chat.handle_citizen_message(
            db, report, user, now, question_key=body.question_key, option=body.option, text=body.text
        )
    except GuideError as error:
        raise HTTPException(error.status_code, str(error)) from error
    db.commit()

    incident = outcome.incident
    await notify.chat_messages(outcome.messages, user.id)
    await notify.guide_danger(incident.id, report.id, outcome.flags)
    if outcome.answered or outcome.flags or outcome.by_model:
        await notify.guide_updated(guide_questions.guide_view(db, incident))
        await notify.incident_changed(incident, now)  # the new history lines
        # A tap: the model reads the whole incident again. Free text was already read by it.
        if body.question_key is not None and guide_model.is_available():
            background.add_task(analyze_with_model, incident.id, report.id)
    if outcome.pending is not None:
        # The model was slower than MODEL_WAIT_S: finish after the response is sent.
        background.add_task(
            finish_late_reading, outcome.pending, report.id, outcome.citizen_message.id, outcome.pending_question
        )
    return {"messages": [guide_chat.message_view(m) for m in outcome.messages]}


async def finish_late_reading(work: asyncio.Future, report_id: int, message_id: int, question_key: str | None) -> None:
    """Wait for the model's late reading and use what is new (see guide_chat.apply_late_reading)."""
    try:
        reading = await asyncio.wait_for(work, timeout=settings.guide_model_timeout_s)
    except TimeoutError:
        logger.warning("Guide model took longer than %s s for a chat message", settings.guide_model_timeout_s)
        return
    except Exception:  # noqa: BLE001 - the model is optional; the rules' reply is already out
        logger.exception("Guide model could not read a chat message")
        return
    if reading is None:
        return
    with SessionLocal() as db:
        report = db.get(Report, report_id)
        now = utcnow()
        outcome = guide_chat.apply_late_reading(db, report, message_id, question_key, reading, now)
        if not outcome.by_model:
            return
        db.commit()
        await notify.chat_messages(outcome.messages, report.user_id)
        await notify.guide_danger(report.incident_id, report.id, outcome.flags)
        await notify.guide_updated(guide_questions.guide_view(db, outcome.incident))
        await notify.incident_changed(outcome.incident, now)


# ------------------------------------------------------------- operator


def _incident(db: Session, incident_id: int) -> Incident:
    incident = db.get(Incident, incident_id)
    if incident is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Сигналът не е намерен")
    return incident


@router.get("/incidents/{incident_id}/chat")
def incident_chat(
    incident_id: int,
    user: User = Depends(require_role(OPERATOR)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """The chats of all reports of the incident; each message carries its report."""
    return guide_chat.operator_chat_view(db, _incident(db, incident_id))


@router.post("/incidents/{incident_id}/chat", status_code=status.HTTP_201_CREATED)
async def write_to_reporter(
    incident_id: int,
    body: OperatorChatIn,
    user: User = Depends(require_role(OPERATOR)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """A free message to the person who sent one report of the incident."""
    incident = _incident(db, incident_id)
    now = utcnow()
    try:
        message = guide_chat.operator_text(db, incident, body.report_id, user, body.text, now)
    except GuideError as error:
        raise HTTPException(error.status_code, str(error)) from error
    db.commit()

    citizen_id = db.get(Report, body.report_id).user_id
    await notify.chat_messages([message], citizen_id)
    await notify.incident_changed(incident, now)  # the new history line
    return guide_chat.operator_message_view(message)
