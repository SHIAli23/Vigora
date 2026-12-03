"""The logged-in user's own profile, settings and password."""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import settings as app_settings
from app.database import get_db, utcnow
from app.deps import get_current_user
from app.models import CITIZEN, Incident, Report, User, UserSettings, WitnessRequest
from app.rules import TEAM_KIND_LABELS, get_type
from app.schemas import PasswordIn, SettingsIn
from app.security import hash_password, verify_password
from app.services import language
from app.services.incidents import STATUS_LABELS, iso
from app.services.ratelimit import RateLimiter

router = APIRouter(prefix="/api/me", tags=["me"])

password_limiter = RateLimiter(
    app_settings.password_limit_count, app_settings.password_limit_minutes
)

MIN_PASSWORD_LENGTH = 8


def get_settings(db: Session, user_id: int) -> UserSettings:
    """The user's settings; a user without a row gets the defaults (not saved)."""
    row = db.get(UserSettings, user_id)
    if row is None:
        row = UserSettings(user_id=user_id, witness_questions=True, language="bg")
    return row


def settings_view(row: UserSettings) -> dict[str, Any]:
    return {"witness_questions": row.witness_questions, "language": row.language}


def activity(db: Session, user: User) -> dict[str, Any]:
    """What a citizen has done: reports, confirmed ones, witness answers and the last report."""
    sent = db.scalar(select(func.count()).select_from(Report).where(Report.user_id == user.id))
    # Confirmed: someone else reported the same incident or a witness said yes, the same
    # count the citizen sees on each report.
    confirmed = db.scalar(
        select(func.count())
        .select_from(Report)
        .join(Incident, Report.incident_id == Incident.id)
        .where(
            Report.user_id == user.id,
            (Incident.reports_count > 1) | (Incident.witness_yes > 0),
        )
    )
    answers = db.scalar(
        select(func.count())
        .select_from(WitnessRequest)
        .where(WitnessRequest.user_id == user.id, WitnessRequest.answer.is_not(None))
    )
    last = db.scalar(
        select(Report).where(Report.user_id == user.id).order_by(Report.id.desc()).limit(1)
    )
    last_view = None
    if last is not None:
        last_view = {
            "type": last.type,
            "type_label": get_type(last.type).label,
            "status": last.incident.status,
            "status_label": STATUS_LABELS.get(last.incident.status, last.incident.status),
            "created_at": iso(last.created_at),
        }
    return {
        "reports_sent": sent or 0,
        "reports_confirmed": confirmed or 0,
        "witness_answers": answers or 0,
        "last_report": last_view,
    }


@router.get("/profile")
def profile(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """The profile of any logged-in user. The hidden trust score is never included."""
    result: dict[str, Any] = {
        "username": user.username,
        "full_name": user.full_name,
        "role": user.role,
        "team_name": user.team.name if user.team is not None else None,
        "team_kind": user.team.kind if user.team is not None else None,
        "team_kind_label": TEAM_KIND_LABELS.get(user.team.kind, user.team.kind)
        if user.team is not None
        else None,
        "created_at": iso(user.created_at),
        "settings": settings_view(get_settings(db, user.id)),
        "activity": activity(db, user) if user.role == CITIZEN else None,
    }
    return result


@router.patch("/settings")
def update_settings(
    data: SettingsIn,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    row = db.get(UserSettings, user.id)
    if row is None:
        row = UserSettings(user_id=user.id, witness_questions=True, language="bg")
        db.add(row)
    if data.witness_questions is not None:
        row.witness_questions = data.witness_questions
    if data.language is not None:
        row.language = data.language
        language.remember(user.id, data.language)
    row.updated_at = utcnow()
    db.commit()
    return settings_view(row)


@router.post("/password")
def change_password(
    data: PasswordIn,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    # Counted before the password is checked, so guessing the current one is slowed down.
    if not password_limiter.allow(user.id, utcnow()):
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS, "Твърде много опити. Опитайте след малко."
        )
    if not verify_password(data.current_password, user.password_hash):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Текущата парола е грешна")
    if len(data.new_password) < MIN_PASSWORD_LENGTH:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Новата парола трябва да е поне {MIN_PASSWORD_LENGTH} знака",
        )
    if data.new_password == data.current_password:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "Новата парола трябва да е различна от текущата"
        )
    user.password_hash = hash_password(data.new_password)
    db.commit()
    return {"status": "ok"}
