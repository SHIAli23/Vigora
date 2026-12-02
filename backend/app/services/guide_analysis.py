"""Runs the guide's language model after a report or an answer, after the response is sent.

Runs as a FastAPI background task, so the citizen never waits for the model; the model itself
runs in a worker thread. The rules' result is already stored and shown. When the model gives a
usable answer in time, it is stored next to the rules' one and the operators get "guide_updated".
Any error, a timeout or an empty answer is logged and ignored: the rules' result stays.
"""

import asyncio
import logging

from app import notify
from app.config import settings
from app.database import SessionLocal, utcnow
from app.models import Incident
from app.services import guide_model, guide_questions

logger = logging.getLogger(__name__)


async def analyze_with_model(incident_id: int, report_id: int | None) -> None:
    try:
        with SessionLocal() as db:
            incident = db.get(Incident, incident_id)
            if incident is None:
                return
            incident_type = incident.type
            text = guide_questions.incident_text(incident, db)
            answers = guide_questions.incident_answers(db, incident_id)

        loop = asyncio.get_running_loop()
        work = loop.run_in_executor(None, guide_model.analyser.analyse, incident_type, text, answers)
        result = await asyncio.wait_for(work, timeout=settings.guide_model_timeout_s)
        if result is None:
            logger.info("Guide model gave no usable answer for incident %s; the rules' result stays", incident_id)
            return

        with SessionLocal() as db:
            incident = db.get(Incident, incident_id)
            guide_questions.store(db, incident, report_id, result, utcnow())
            db.commit()
            view = guide_questions.guide_view(db, incident)
        await notify.guide_updated(view)
    except TimeoutError:
        logger.warning("Guide model took longer than %s s for incident %s; the rules' result stays",
                       settings.guide_model_timeout_s, incident_id)
    except Exception:  # noqa: BLE001 - the guide model is optional and must never break a report
        logger.exception("Guide model failed for incident %s", incident_id)
