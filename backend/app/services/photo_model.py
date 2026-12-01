"""Our trained photo classifier: does a report photo show what was reported?

The model (trained in ml/, published on Hugging Face as settings.photo_model_id) sorts a photo
into "fire", "accident" or "normal". It is optional: it runs only when PHOTO_MODEL_ENABLED is
true and the packages in requirements-vision.txt are installed. torch and transformers are
imported inside functions, so the server starts and the tests run without them.

The result is a hint for the operator, never a verdict: it does not change the urgency and never
rejects a report.
"""

import io
import logging
import threading
from dataclasses import dataclass
from functools import cache

from app.config import settings

logger = logging.getLogger(__name__)

# The same classes as ml/classes.py (copied: the server must not import ml/).
CLASSES = ("fire", "accident", "normal")
LABELS_BG = {
    "fire": "пожар",
    "accident": "катастрофа",
    "normal": "нищо опасно",
}
# Which incident type each class confirms. "normal" confirms none.
CONFIRMS_INCIDENT: dict[str, str | None] = {
    "fire": "fire",
    "accident": "accident",
    "normal": None,
}
# Report types the model can confirm or contradict. For the others it only describes the photo.
CHECKED_TYPES = frozenset(t for t in CONFIRMS_INCIDENT.values() if t)

VERDICT_MATCH = "съвпада"
VERDICT_MISMATCH = "не съвпада"
VERDICT_UNSURE = "не е сигурно"

_pipeline = None
_lock = threading.Lock()


@dataclass(frozen=True)
class PhotoMatch:
    """What the model's answer means for a report of a given type."""

    matches: bool | None  # True / False, or None when not sure or not comparable
    description: str  # for example "снимката показва пожар"


@cache
def _libraries_installed() -> bool:
    try:
        import torch  # noqa: F401
        import transformers  # noqa: F401
    except ImportError:
        return False
    return True


def is_available() -> bool:
    """True when the photo check is turned on and torch and transformers can be imported."""
    return settings.photo_model_enabled and _libraries_installed()


def _get_pipeline():
    """Load the image-classification pipeline once (downloaded on first use, then cached)."""
    global _pipeline
    with _lock:
        if _pipeline is None:
            from transformers import pipeline

            logger.info("Loading photo model %s", settings.photo_model_id)
            _pipeline = pipeline("image-classification", model=settings.photo_model_id, device=-1)
        return _pipeline


def warm_up() -> None:
    """Load the model ahead of the first photo. Errors are logged; the next photo tries again."""
    try:
        _get_pipeline()
    except Exception:  # noqa: BLE001 - the photo check is optional
        logger.exception("Could not load photo model %s", settings.photo_model_id)


def classify(image_bytes: bytes) -> tuple[str, float]:
    """The most likely class of a photo and its confidence (0 to 1). Slow: run it in a thread."""
    from PIL import Image

    classifier = _get_pipeline()
    with Image.open(io.BytesIO(image_bytes)) as image:
        rgb = image.convert("RGB")
    with _lock:  # one photo at a time keeps memory use predictable
        best = classifier(rgb, top_k=1)[0]
    return best["label"], float(best["score"])


def describe(label: str) -> str:
    """What the photo shows, in Bulgarian."""
    if label == "normal":
        return "снимката не показва нищо опасно"
    return f"снимката показва {LABELS_BG.get(label, label)}"


def match(report_type: str, label: str, confidence: float) -> PhotoMatch:
    """Compare the model's answer with the type of the report.

    For fire and accident reports: a confident answer that confirms the type matches; a
    confident "normal" (or the other class) does not; a low confidence is "not sure" (None).
    For the other report types the model can't confirm anything: matches is None, but the
    description still says what the photo shows.
    """
    sure = confidence >= settings.photo_model_min_confidence
    description = describe(label) if sure else f"не е сигурно, по-скоро {LABELS_BG.get(label, label)}"
    if report_type not in CHECKED_TYPES or not sure:
        return PhotoMatch(matches=None, description=description)
    return PhotoMatch(matches=CONFIRMS_INCIDENT.get(label) == report_type, description=description)


def verdict(report_type: str, matches: bool | None) -> str:
    """The short verdict for the operator; "" when this report type is not compared."""
    if matches is True:
        return VERDICT_MATCH
    if matches is False:
        return VERDICT_MISMATCH
    return VERDICT_UNSURE if report_type in CHECKED_TYPES else ""


def incident_photo_analyses(incident) -> list:
    """The model results of all report and witness photos of an incident, oldest first."""
    rows = [report.photo_analysis for report in incident.reports]
    rows += [request.photo_analysis for request in incident.witness_requests]
    return sorted((r for r in rows if r is not None), key=lambda r: r.id or 0)


def analysis_view(row, report_type: str) -> dict:
    """A model result as shown to the operator."""
    return {
        "name": row.name,
        "label": row.label,
        "label_bg": LABELS_BG.get(row.label, row.label),
        "confidence": round(row.confidence, 3),
        "matches": row.matches,
        "verdict": verdict(report_type, row.matches),
        "description": row.description,
    }
