"""Where a report photo probably comes from: taken on the spot, AI-generated or from the internet.

Two things are combined into one line for the operator:

- our real-vs-AI model (trained in ml/ with --task origin, published on Hugging Face as
  settings.photo_origin_model). It is optional: it runs only when PHOTO_ORIGIN_ENABLED is true
  and the packages in requirements-vision.txt are installed. torch and transformers are imported
  inside functions, so the server starts and the tests run without them.
- the photo check (services/photo_check): camera data, date, place, a photo sent before.

The model looks at the ORIGINAL uploaded bytes, before the metadata is removed and the photo is
saved again (re-saving would change the fine traces a generator leaves). The original is only
held in memory until the model is done; only the result is stored.

Without the model the same rules run on the photo check alone (they then never say "generated").
The result is a hint for the operator, never a verdict: it does not change the urgency and never
rejects a report.
"""

import asyncio
import io
import json
import logging
import threading
from dataclasses import dataclass, field
from functools import cache

from fastapi import UploadFile
from sqlalchemy import select

from app.config import settings
from app.database import SessionLocal, utcnow
from app.models import Incident, PhotoCheck, PhotoOrigin
from app.services import photo_check as pc
from app.services.photos import incident_photo_checks

logger = logging.getLogger(__name__)

# The model's classes (copied from ml/origin_classes.py: the server must not import ml/).
LABEL_REAL = "real"
LABEL_AI = "ai"

# From this confidence on, the model's "ai" counts as "probably generated".
AI_MIN_CONFIDENCE = 0.7

# The photos the model was trained on had at most this longer side, and it was evaluated on the
# middle square of each photo; uploads are prepared the same way.
TRAINING_MAX_SIDE = 1024

# The four answers. "short" is what the operator panel shows after "Произход: ".
GENERATED = "generated"
INTERNET = "internet"
ON_THE_SPOT = "on_the_spot"
UNSURE = "unsure"
TEXTS = {
    GENERATED: ("Вероятно генерирана снимка", "вероятно генерирана"),
    INTERNET: ("Вероятно от интернет", "вероятно от интернет"),
    ON_THE_SPOT: ("Снимка от мястото", "снимка от мястото"),
    UNSURE: ("Не е сигурно", "не е сигурно"),
}

_pipeline = None
_lock = threading.Lock()


# ------------------------------------------------------------------- the rules


@dataclass(frozen=True)
class CheckFacts:
    """What the photo check found, as yes/no facts (read from its reasons)."""

    has_camera: bool = False  # camera make or model in the photo's data
    taken_today: bool = False  # the date taken is within a day of the report
    same_place: bool = False  # the GPS point is near the report
    reasons_against: tuple[str, ...] = ()  # reasons it was not taken here and now (in Bulgarian)


@dataclass(frozen=True)
class Origin:
    key: str  # GENERATED, INTERNET, ON_THE_SPOT or UNSURE
    level: str  # ok, check or warning (the same levels as the photo check)
    reasons: tuple[str, ...] = field(default=())

    @property
    def text(self) -> str:
        return TEXTS[self.key][0]

    @property
    def short(self) -> str:
        return TEXTS[self.key][1]

    @property
    def line(self) -> str:
        """The whole Bulgarian line, with the reasons."""
        return f"{self.text}: {'; '.join(self.reasons)}" if self.reasons else self.text


def check_facts(reasons: list[str]) -> CheckFacts:
    """Turn the photo check's reasons (stored as Bulgarian texts) into facts."""
    against = tuple(
        r
        for r in reasons
        if r in (pc.REASON_NO_CAMERA, pc.REASON_REUSED)
        or r.startswith((pc.REASON_OLD_START, pc.REASON_FAR_START))
    )
    return CheckFacts(
        has_camera=any(r.startswith(pc.REASON_CAMERA_START) for r in reasons),
        taken_today=pc.REASON_TODAY in reasons,
        same_place=pc.REASON_SAME_PLACE in reasons,
        reasons_against=against,
    )


def combine(label: str | None, confidence: float | None, facts: CheckFacts) -> Origin:
    """Where the photo probably comes from. label / confidence are None when the model is off.

    The rules, checked in this order (the first that fits wins):
    """
    # 1. The model is at least 70% sure the photo was made by an image generator.
    if label == LABEL_AI and confidence is not None and confidence >= AI_MIN_CONFIDENCE:
        return Origin(GENERATED, pc.LEVEL_WARNING)

    # 2. The photo check found a sign it was not taken here and now: no camera data, a date or
    #    place far from the report, or the same photo was sent before.
    if facts.reasons_against:
        return Origin(INTERNET, pc.LEVEL_CHECK, facts.reasons_against)

    # 3. The model says "real" (or is off) and the camera data says: taken today, near the report.
    if label in (LABEL_REAL, None) and facts.has_camera and facts.taken_today and facts.same_place:
        return Origin(ON_THE_SPOT, pc.LEVEL_OK)

    # 4. Anything else: the operator has to look.
    return Origin(UNSURE, pc.LEVEL_CHECK)


# ------------------------------------------------------------------- the model


@cache
def _libraries_installed() -> bool:
    try:
        import torch  # noqa: F401
        import transformers  # noqa: F401
    except ImportError:
        return False
    return True


def is_available() -> bool:
    """True when the origin model is turned on and torch and transformers can be imported."""
    return settings.photo_origin_enabled and _libraries_installed()


def _get_pipeline():
    """Load the image-classification pipeline once (downloaded on first use, then cached)."""
    global _pipeline
    with _lock:
        if _pipeline is None:
            from transformers import pipeline

            logger.info("Loading photo origin model %s", settings.photo_origin_model)
            _pipeline = pipeline("image-classification", model=settings.photo_origin_model, device=-1)
        return _pipeline


def warm_up() -> None:
    """Load the model ahead of the first photo. Errors are logged; the next photo tries again."""
    try:
        _get_pipeline()
    except Exception:  # noqa: BLE001 - the origin model is optional
        logger.exception("Could not load photo origin model %s", settings.photo_origin_model)


def _prepare(image):
    """Upright RGB, longer side at most 1024 px, the middle square: as in training."""
    from PIL import Image, ImageOps

    image = ImageOps.exif_transpose(image).convert("RGB")
    image.thumbnail((TRAINING_MAX_SIDE, TRAINING_MAX_SIDE), Image.Resampling.LANCZOS)
    side = min(image.size)
    left, top = (image.width - side) // 2, (image.height - side) // 2
    return image.crop((left, top, left + side, top + side))


def classify(image_bytes: bytes) -> tuple[str, float]:
    """The model's answer ("real" or "ai") and its confidence (0 to 1). Slow: run it in a thread."""
    from PIL import Image

    classifier = _get_pipeline()
    with Image.open(io.BytesIO(image_bytes)) as image:
        prepared = _prepare(image)
    with _lock:  # one photo at a time keeps memory use predictable
        best = classifier(prepared, top_k=1)[0]
    return best["label"], float(best["score"])


async def original_bytes(upload: UploadFile) -> bytes:
    """The uploaded file as it was sent (save_photo already read and checked it)."""
    await upload.seek(0)
    return await upload.read()


async def analyze_origin(photo_name: str, incident_id: int, original: bytes) -> None:
    """Classify the original photo, store the combined result and tell the operators.

    Runs as a background task after the response is sent. Any error is logged and ignored: the
    report is already saved, and the line from the photo check alone is still shown.
    """
    # Imported here: app.services.incidents imports this module (for the incident detail).
    from app.realtime import manager
    from app.services.incidents import incident_summary

    try:
        loop = asyncio.get_running_loop()
        label, confidence = await loop.run_in_executor(None, classify, original)
        del original  # only the result is kept

        now = utcnow()
        with SessionLocal() as db:
            incident = db.get(Incident, incident_id)
            if incident is None:
                return
            if db.scalar(select(PhotoOrigin.id).where(PhotoOrigin.name == photo_name)):
                return  # already done
            check = db.scalar(select(PhotoCheck).where(PhotoCheck.name == photo_name))
            facts = check_facts(json.loads(check.reasons)) if check else CheckFacts()
            origin = combine(label, confidence, facts)
            db.add(
                PhotoOrigin(
                    name=photo_name,
                    label=label,
                    confidence=confidence,
                    level=origin.level,
                    text=origin.line[:500],
                    model=settings.photo_origin_model,
                    created_at=now,
                )
            )
            db.commit()
            await manager.to_operators("incident.updated", incident_summary(incident, now))
    except Exception:  # noqa: BLE001 - the origin model is optional and must never break a report
        logger.exception("Photo origin check failed for %s", photo_name)


# ------------------------------------------------------------------- the view


def origin_view(check: PhotoCheck, row: PhotoOrigin | None) -> dict:
    """The combined line for one photo, as shown to the operator."""
    facts = check_facts(json.loads(check.reasons))
    origin = combine(row.label if row else None, row.confidence if row else None, facts)
    # The confidence is shown only when the line rests on the model's answer.
    shown = row is not None and origin.key in (GENERATED, ON_THE_SPOT)
    return {
        "name": check.name,
        "key": origin.key,  # the clients show text and short by this key, in their language
        "level": origin.level,
        "text": origin.text,
        "short": origin.short,
        "line": origin.line,
        "reasons": list(origin.reasons),
        "confidence": round(row.confidence, 3) if shown else None,
        "model_label": row.label if row else None,
        "model": row.model if row else None,
    }


def incident_photo_origins(incident: Incident) -> list[dict]:
    """The origin line of every checked report and witness photo of an incident, oldest first."""
    rows = {r.photo: r.photo_origin for r in incident.reports if r.photo}
    rows |= {w.photo: w.photo_origin for w in incident.witness_requests if w.photo}
    return [origin_view(check, rows.get(check.name)) for check in incident_photo_checks(incident)]
