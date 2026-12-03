"""The language each user reads the app in: "bg" (the default) or "en", from their profile setting.

Texts the backend writes itself (the situation guide, the assistant's fixed chat lines,
notification titles) are sent in this language. Free text written by people is never translated.

The setting is read once per user and kept in memory; PATCH /api/me/settings updates it
(remember), so live events (WebSocket) and notifications can use it without a database query.
"""

from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models import LANGUAGES, UserSettings

DEFAULT = "bg"

_cache: dict[int, str] = {}


def normalize(language: str | None) -> str:
    return language if language in LANGUAGES else DEFAULT


def of(user_id: int | None, db: Session | None = None) -> str:
    """The user's language; a user without settings reads Bulgarian."""
    if user_id is None:
        return DEFAULT
    if user_id in _cache:
        return _cache[user_id]
    if db is not None:
        row = db.get(UserSettings, user_id)
        language = normalize(row.language if row else None)
    else:
        with SessionLocal() as session:
            row = session.get(UserSettings, user_id)
            language = normalize(row.language if row else None)
    _cache[user_id] = language
    return language


def remember(user_id: int, language: str) -> None:
    """The user changed the setting."""
    _cache[user_id] = normalize(language)


def clear() -> None:
    """Forget every cached setting (tests start each with a fresh database)."""
    _cache.clear()
