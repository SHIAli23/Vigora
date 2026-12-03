"""The situation guide: the operator's view and follow-up questions, and the citizen's answers."""

from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app import notify
from app.database import get_db, utcnow
from app.deps import require_role
from app.models import CITIZEN, OPERATOR, GuideQuestion, Incident, User
from app.schemas import GuideAnswerIn, GuideAskIn
from app.services import guide_chat, guide_model, guide_questions, language
from app.services.guide_analysis import analyze_with_model
from app.services.guide_questions import GuideError

router = APIRouter(prefix="/api", tags=["guide"])


def _incident(db: Session, incident_id: int) -> Incident:
    incident = db.get(Incident, incident_id)
    if incident is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Сигналът не е намерен")
    return incident


# ------------------------------------------------------------- operator


@router.get("/incidents/{incident_id}/guide")
def incident_guide(
    incident_id: int,
    user: User = Depends(require_role(OPERATOR)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Situations, flags, steps and the follow-up questions with their status and answers."""
    return guide_questions.guide_view(db, _incident(db, incident_id), language.of(user.id, db))


@router.post("/incidents/{incident_id}/guide/questions", status_code=status.HTTP_201_CREATED)
async def ask_question(
    incident_id: int,
    body: GuideAskIn,
    user: User = Depends(require_role(OPERATOR)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Send one question from the list to the person who reported."""
    incident = _incident(db, incident_id)
    now = utcnow()
    try:
        row = guide_questions.ask(db, incident, user, body.key, body.report_id, now)
    except GuideError as error:
        raise HTTPException(error.status_code, str(error)) from error
    message = guide_chat.operator_question(db, row, now)  # the same question in the chat
    db.commit()

    await notify.guide_question(row, row.report.user_id)
    await notify.chat_messages([message], row.report.user_id)
    views = notify.guide_views(db, incident)
    await notify.guide_updated(views)
    await notify.incident_changed(incident, now)  # the new history line
    return views[language.of(user.id, db)]


# ------------------------------------------------------------- citizen


@router.get("/guide/questions")
def my_questions(
    user: User = Depends(require_role(CITIZEN)),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    """The follow-up questions waiting for my answer."""
    lang = language.of(user.id, db)
    return [guide_questions.question_row_view(row, lang) for row in guide_questions.open_questions_for(db, user)]


@router.post("/guide/questions/{question_id}")
async def answer_question(
    question_id: int,
    body: GuideAnswerIn,
    background: BackgroundTasks,
    user: User = Depends(require_role(CITIZEN)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Answer one of my questions with one of its options and an optional short text."""
    row = db.get(GuideQuestion, question_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Въпросът не е намерен")
    now = utcnow()
    try:
        incident = guide_questions.answer(db, row, user, body.answer, body.text, now)
    except GuideError as error:
        raise HTTPException(error.status_code, str(error)) from error
    # Old clients answer here; the answer shows up in the chat too.
    messages, flags = guide_chat.answer_from_old_client(db, row, now)
    db.commit()

    await notify.chat_messages(messages, user.id)
    await notify.guide_danger(incident.id, row.report_id, flags)
    await notify.guide_updated(notify.guide_views(db, incident))
    await notify.incident_changed(incident, now)
    if guide_model.is_available():
        # The model reads the text again with the new answer, after the response is sent.
        background.add_task(analyze_with_model, incident.id, row.report_id)
    result = guide_questions.current_result(db, incident)
    lang = language.of(user.id, db)
    return {
        "question": guide_questions.question_row_view(row, lang),
        "guide": guide_questions.citizen_guide_view(result, lang),
    }
