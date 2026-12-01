"""Checks a saved report or witness photo with our trained classifier, after the response is sent.

Runs as a FastAPI background task, so the citizen never waits for the model. The model itself
runs in a worker thread. Any error is logged and ignored: the report is already saved.
"""

import asyncio
import logging

from sqlalchemy import select

from app.config import settings
from app.database import SessionLocal, utcnow
from app.models import Incident, PhotoAnalysis
from app.realtime import manager
from app.services import photo_model
from app.services.incidents import add_event, incident_summary

logger = logging.getLogger(__name__)


def event_text(report_type: str, result: photo_model.PhotoMatch, confidence: float) -> str:
    """The line added to the incident's history."""
    text = f"Проверка на снимката: {result.description} ({round(confidence * 100)}%)"
    verdict = photo_model.verdict(report_type, result.matches)
    return f"{text} ({verdict})" if verdict else text


async def analyze_photo(photo_name: str, incident_id: int) -> None:
    """Classify one saved photo, store the result, add an event and tell the operators."""
    try:
        content = (settings.upload_dir / photo_name).read_bytes()
        loop = asyncio.get_running_loop()
        label, confidence = await loop.run_in_executor(None, photo_model.classify, content)

        now = utcnow()
        with SessionLocal() as db:
            incident = db.get(Incident, incident_id)
            if incident is None:
                return
            if db.scalar(select(PhotoAnalysis.id).where(PhotoAnalysis.name == photo_name)):
                return  # already checked
            result = photo_model.match(incident.type, label, confidence)
            db.add(
                PhotoAnalysis(
                    name=photo_name,
                    label=label,
                    confidence=confidence,
                    matches=result.matches,
                    description=result.description,
                    model=settings.photo_model_id,
                    created_at=now,
                )
            )
            add_event(incident, event_text(incident.type, result, confidence), now)
            db.commit()
            await manager.to_operators("incident.updated", incident_summary(incident, now))
    except Exception:  # noqa: BLE001 - the photo check is optional and must never break a report
        logger.exception("Photo check with the model failed for %s", photo_name)
