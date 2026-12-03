"""Explainable urgency score: every point comes with a label that says where it came from."""

from dataclasses import dataclass, field
from datetime import datetime

from app.models import STATUS_NEW, Incident
from app.rules import get_type
from app.services.photo_check import LEVEL_WARNING
from app.services.photos import incident_photo_checks

# Weights. They will be tuned later.
PER_PERSON = 10
MAX_PEOPLE = 5
PER_CONFIRMATION = 8
MAX_CONFIRMATIONS = 6
PHOTO_BONUS = 5
PER_MINUTE_WAITING = 0.5
MAX_WAIT_POINTS = 15
PER_DENIAL = 10
TRUST_DIVISOR = 5

# (minimum score, level), from the highest to the lowest.
LEVELS = [(90, "critical"), (65, "high"), (40, "medium"), (0, "low")]


@dataclass
class Urgency:
    score: int
    level: str
    # Each item is {"label": str, "points": int, "key": str, "params": dict}: the Bulgarian label
    # and, for the clients, the reason's key and its values, so they can show it in any language.
    breakdown: list[dict] = field(default_factory=list)


def level_for(score: float) -> str:
    """The urgency level for a score."""
    for minimum, level in LEVELS:
        if score >= minimum:
            return level
    return LEVELS[-1][1]


@dataclass(frozen=True)
class UrgencySnapshot:
    """The facts the formula needs, at one moment. Built from a live incident (snapshot_of) or
    from its history (services/replay), so both give the same score for the same facts."""

    type: str
    people_affected: int
    reports_count: int
    witness_yes: int
    witness_no: int
    has_photo: bool
    photo_levels: tuple[str, ...]  # photo check levels of the photos sent so far
    status: str
    created_at: datetime | None


def snapshot_of(incident: Incident) -> UrgencySnapshot:
    """The incident as it is now."""
    return UrgencySnapshot(
        type=incident.type,
        people_affected=incident.people_affected or 0,
        reports_count=incident.reports_count or 1,
        witness_yes=incident.witness_yes or 0,
        witness_no=incident.witness_no or 0,
        has_photo=bool(incident.has_photo),
        photo_levels=tuple(check.level for check in incident_photo_checks(incident)),
        status=incident.status,
        created_at=incident.created_at,
    )


def calculate(incident: Incident, avg_trust: float, now: datetime) -> Urgency:
    """Calculate the urgency of an incident and explain each part of the score."""
    return calculate_snapshot(snapshot_of(incident), avg_trust, now)


def calculate_snapshot(snap: UrgencySnapshot, avg_trust: float, now: datetime) -> Urgency:
    """The formula itself, on a snapshot of the facts."""
    # (label, points, key, params)
    parts: list[tuple[str, float, str, dict]] = []
    incident_type = get_type(snap.type)

    parts.append((f"Тип: {incident_type.label}", incident_type.base_score, "type", {"type": snap.type}))

    people = snap.people_affected
    if people > 0:
        parts.append((f"Засегнати хора: {people}", PER_PERSON * min(people, MAX_PEOPLE), "people", {"count": people}))

    confirmations = max(snap.reports_count - 1, 0) + snap.witness_yes
    if confirmations > 0:
        parts.append(
            (
                f"Потвърждения: {confirmations}",
                PER_CONFIRMATION * min(confirmations, MAX_CONFIRMATIONS),
                "confirmations",
                {"count": confirmations},
            )
        )

    if snap.has_photo:
        # A photo counts only if at least one is not suspicious. Photos without a check result
        # (saved before checks existed) count as not suspicious.
        levels = snap.photo_levels
        if levels and all(level == LEVEL_WARNING for level in levels):
            parts.append(("Снимката е съмнителна", 0, "photoSuspicious", {}))
        else:
            parts.append(("Има снимка", PHOTO_BONUS, "photo", {}))

    # Waiting adds points only until an operator acts on the incident.
    if snap.status == STATUS_NEW and snap.created_at is not None:
        minutes = max((now - snap.created_at).total_seconds() / 60, 0)
        wait_points = min(minutes * PER_MINUTE_WAITING, MAX_WAIT_POINTS)
        if wait_points >= 1:
            parts.append((f"Чака {int(minutes)} мин", wait_points, "waiting", {"minutes": int(minutes)}))

    denials = snap.witness_no
    if denials > 0:
        parts.append((f"Отхвърляния от свидетели: {denials}", -PER_DENIAL * denials, "denials", {"count": denials}))

    trust_points = (avg_trust - 50) / TRUST_DIVISOR
    if abs(trust_points) >= 1:
        parts.append(("Репутация на подателите", trust_points, "trust", {}))

    score = max(round(sum(part[1] for part in parts)), 0)
    breakdown = [
        {"label": label, "points": round(points), "key": key, "params": params}
        for label, points, key, params in parts
    ]
    return Urgency(score=score, level=level_for(score), breakdown=breakdown)
