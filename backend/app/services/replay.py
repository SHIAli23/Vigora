"""The full story of one incident as an ordered list of moments, for the operator's replay.

Built only from what is already stored: the history lines (incident_events), the reports, the
witness requests, the follow-up questions and the photo checks. Nothing is stored for it.

How it is built:
  1. every history line becomes a moment; its kind is read from the line's fixed wording
     (the texts the backend writes, e.g. "Назначен: ...", "Свидетел на 120 м потвърди");
  2. the stored rows are attached to the line written at the same moment (same kind, same time),
     which gives the data for drawing: the report point, the witness answer and distance, the team;
  3. rows that have no line of their own (photo checks, or data from before the line existed)
     become moments too, so nothing is missing;
  4. for each moment the urgency is recomputed with the same formula as the live queue
     (services/urgency), from the counts at that moment.

Privacy: witnesses appear only as an answer and a distance with an invented, repeatable
direction (flagged "approximate"); never their id, name or location. Reporters appear only as
first name + initial.
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    ANSWER_NO,
    ANSWER_YES,
    STATUS_ASSIGNED,
    STATUS_FALSE,
    STATUS_NEW,
    STATUS_RESOLVED,
    GuideQuestion,
    Incident,
    PhotoCheck,
    Team,
)
from app.rules import get_type
from app.seed import TEAMS as BASE_TEAMS
from app.services import event_keys, urgency
from app.services.geo import distance_m
from app.services.incidents import STATUS_LABELS, iso
from app.services.photo_check import LEVEL_CHECK, LEVEL_OK, LEVEL_WARNING

# Moment kinds.
REPORT = "report"
REPORT_MERGED = "report_merged"
WITNESS_ASKED = "witness_asked"
WITNESS_ANSWER = "witness_answer"
GUIDE_QUESTION = "guide_question"
GUIDE_ANSWER = "guide_answer"
ASSIGNED = "assigned"
TEAM_STATUS = "team_status"
PHOTO_CHECK = "photo_check"
CLOSED = "closed"
OTHER = "other"

LEVEL_LABELS = {"critical": "Критичен", "high": "Висок", "medium": "Среден", "low": "Нисък"}
PHOTO_LEVEL_TEXTS = {LEVEL_OK: "изглежда истинска", LEVEL_CHECK: "провери", LEVEL_WARNING: "внимание"}
# A team closer than this to the incident is "already there": its position is not a start point.
AT_INCIDENT_M = 50
EARTH_RADIUS_M = 6_371_000


@dataclass
class Moment:
    at: datetime
    kind: str
    text: str
    data: dict[str, Any] = field(default_factory=dict)
    order: int = 0  # keeps the history order for moments at the same time


# ------------------------------------------------------------- small helpers


def short_name(full_name: str | None) -> str:
    """ "Иван Петров" -> "Иван П." (first name and the initial of the last one)."""
    parts = (full_name or "").split()
    if not parts:
        return "Гражданин"
    return parts[0] if len(parts) == 1 else f"{parts[0]} {parts[-1][0]}."


def approximate_point(lat: float, lng: float, distance: float, seed: int) -> dict[str, Any]:
    """A point at the real distance from (lat, lng) in an invented but repeatable direction.

    The direction comes from a hash of `seed` (the witness request), so the same answer is
    always drawn in the same place, but it says nothing about where the witness really was.
    """
    bearing = int(hashlib.sha256(f"replay-witness-{seed}".encode()).hexdigest()[:8], 16) % 360
    angle = math.radians(bearing)
    d_lat = distance * math.cos(angle) / EARTH_RADIUS_M
    d_lng = distance * math.sin(angle) / (EARTH_RADIUS_M * math.cos(math.radians(lat)))
    return {
        "lat": round(lat + math.degrees(d_lat), 6),
        "lng": round(lng + math.degrees(d_lng), 6),
        "bearing_deg": bearing,
        "approximate": True,
    }


def _status_from_label(label: str) -> str | None:
    """A team's status word in a history line ("екипът е на място") -> the status key."""
    for key, text in STATUS_LABELS.items():
        if text.lower() == label:
            return key
    return None


def classify(text: str, team_names: list[str]) -> tuple[str, dict[str, Any]]:
    """The kind of a history line, from the fixed wording the backend writes."""
    if text.startswith("Нов сигнал:"):
        return REPORT, {}
    if text.startswith("Обединен дублиран сигнал") or text.startswith("Повторен сигнал от същия човек"):
        return REPORT_MERGED, {}
    if text.startswith("Изпратен въпрос до"):
        return WITNESS_ASKED, {}
    if text.startswith("Свидетел на "):
        return WITNESS_ANSWER, {}
    if text.startswith("Въпрос към подателя:"):
        return GUIDE_QUESTION, {}
    if text.startswith("Отговор:"):
        return GUIDE_ANSWER, {}
    if text.startswith("Проверка на снимката"):
        return PHOTO_CHECK, {}
    if text.startswith("Назначен: "):
        return ASSIGNED, {"team_name": text.removeprefix("Назначен: ")}
    if text in ("Приключен от оператор", "Маркиран като фалшив сигнал"):
        return CLOSED, {"status": STATUS_RESOLVED if text.startswith("Приключен") else STATUS_FALSE}
    for name in sorted(team_names, key=len, reverse=True):  # "Линейка 10" before "Линейка 1"
        if text.startswith(f"{name}: "):
            status = _status_from_label(text.removeprefix(f"{name}: "))
            if status is not None:
                kind = CLOSED if status == STATUS_RESOLVED else TEAM_STATUS
                return kind, {"team_name": name, "status": status}
    return OTHER, {}


# ------------------------------------------------------------- the story


def build_replay(db: Session, incident: Incident) -> dict[str, Any]:
    """The incident's basics and its moments in time order, each with the urgency at that time."""
    incident_type = get_type(incident.type)
    teams = {team.name: team for team in db.scalars(select(Team))}
    reports = sorted(incident.reports, key=lambda r: (r.created_at, r.id))
    requests = sorted(incident.witness_requests, key=lambda w: w.id)
    questions = list(
        db.scalars(select(GuideQuestion).where(GuideQuestion.incident_id == incident.id).order_by(GuideQuestion.id))
    )
    photo_names = [r.photo for r in reports if r.photo] + [w.photo for w in requests if w.photo]
    checks = {c.name: c for c in db.scalars(select(PhotoCheck).where(PhotoCheck.name.in_(photo_names)))} if photo_names else {}

    # 1. Every history line, classified.
    moments: list[Moment] = []
    for order, event in enumerate(incident.events):
        kind, data = classify(event.text, list(teams))
        moments.append(Moment(event.created_at, kind, event.text, data, order))

    # 2. Attach the stored rows to the line written at the same moment, or add them on their own.
    def attach(kind: str, at: datetime | None, data: dict[str, Any], text: str) -> None:
        if at is None:
            return
        for m in moments:
            if m.kind == kind and m.at == at and not m.data.get("_matched"):
                m.data.update(data)
                m.data["_matched"] = True
                return
        moments.append(Moment(at, kind, text, {**data, "_matched": True}, len(moments)))

    for i, report in enumerate(reports):
        kind = REPORT if i == 0 else REPORT_MERGED
        attach(
            kind,
            report.created_at,
            {"lat": report.lat, "lng": report.lng, "reporter": short_name(report.user.full_name if report.user else None),
             "people_affected": report.people_affected, "has_photo": report.photo is not None},
            f"Нов сигнал: {incident_type.label}" if i == 0 else "Обединен сигнал",
        )

    asked_groups: dict[datetime, int] = {}
    for request in requests:
        asked_groups[request.asked_at] = asked_groups.get(request.asked_at, 0) + 1
    for at, count in asked_groups.items():
        text = "Изпратен въпрос до 1 човек наблизо" if count == 1 else f"Изпратен въпрос до {count} души наблизо"
        attach(WITNESS_ASKED, at, {"count": count, "radius_m": incident_type.witness_radius_m}, text)

    for request in requests:
        if request.answer is None:
            continue
        data = {"answer": request.answer, "distance_m": round(request.distance_m),
                **approximate_point(incident.lat, incident.lng, request.distance_m, request.id)}
        attach(WITNESS_ANSWER, request.answered_at, data, f"Свидетел на {round(request.distance_m)} м отговори")

    for q in questions:
        attach(GUIDE_QUESTION, q.asked_at, {"question_key": q.key}, f"Въпрос към подателя: {q.text}")
        if q.answer is not None:
            attach(GUIDE_ANSWER, q.answered_at, {"question_key": q.key, "answer": q.answer}, f"Отговор: {q.text}")

    for name in photo_names:
        check = checks.get(name)
        if check is not None:
            moments.append(
                Moment(check.created_at, PHOTO_CHECK,
                       f"Проверка на снимката: {PHOTO_LEVEL_TEXTS.get(check.level, check.level)}",
                       {"photo_level": check.level, "_matched": True}, len(moments))
            )

    # Teams named in the lines: their id and an approximate start point.
    for m in moments:
        name = m.data.pop("team_name", None)
        if name is not None:
            team = teams.get(name)
            m.data["team_id"] = team.id if team else None
            m.data["team_name"] = name
        if m.kind == ASSIGNED:
            m.data.setdefault("status", STATUS_ASSIGNED)
        m.data.pop("_matched", None)

    moments.sort(key=lambda m: (m.at, m.order))
    start = reports[0].created_at if reports else incident.created_at
    return {
        "incident": {
            "id": incident.id,
            "type": incident.type,
            "type_label": incident_type.label,
            "lat": incident.lat,
            "lng": incident.lng,
            "created_at": iso(incident.created_at),
            "closed_at": iso(incident.closed_at),
            "status": incident.status,
            "status_label": STATUS_LABELS.get(incident.status, incident.status),
            "witness_radius_m": incident_type.witness_radius_m,
        },
        "teams": _team_starts(incident, moments, teams),
        "moments": _with_urgency(incident, moments, reports, requests, checks, start),
    }


def _team_starts(incident: Incident, moments: list[Moment], teams: dict[str, Team]) -> list[dict[str, Any]]:
    """Where each team sent to the incident started from, for a straight-line animation.

    The database keeps no base for a team, and a team's position is set to the incident when it
    arrives. So the base from the demo list (seed.TEAMS) is used; otherwise the team's stored
    position, unless it is already at the incident. Always approximate.
    """
    bases = {name: (lat, lng) for _, name, _, lat, lng in BASE_TEAMS}
    result = []
    for name in dict.fromkeys(m.data["team_name"] for m in moments if m.kind == ASSIGNED and "team_name" in m.data):
        team = teams.get(name)
        if name in bases:
            lat, lng = bases[name]
            source = "base"
        elif team is not None and distance_m(team.lat, team.lng, incident.lat, incident.lng) > AT_INCIDENT_M:
            lat, lng = team.lat, team.lng
            source = "position"
        else:
            continue
        result.append({"team_id": team.id if team else None, "name": name, "kind": team.kind if team else None,
                       "start": {"lat": lat, "lng": lng}, "start_from": source, "approximate": True})
    return result


def _with_urgency(incident, moments, reports, requests, checks, start: datetime) -> list[dict[str, Any]]:
    """Each moment as JSON, with the urgency recomputed from the counts at that time."""
    out = []
    for m in moments:
        snap, trust = _snapshot_at(incident, m.at, reports, requests, checks, moments)
        result = urgency.calculate_snapshot(snap, trust, m.at)
        out.append(
            {
                "t": round((m.at - start).total_seconds()),
                "time": iso(m.at),
                "kind": m.kind,
                "text": m.text,
                "event": event_keys.describe(m.text, [n for n in [m.data.get("team_name")] if n]),
                "level": result.level,
                "level_label": LEVEL_LABELS[result.level],
                "score": result.score,
                **m.data,
            }
        )
    return out


def _snapshot_at(incident, at: datetime, reports, requests, checks, moments):
    """The facts of the urgency formula as they were at time `at`."""
    so_far = [r for r in reports if r.created_at <= at]
    users, unique_users = set(), []
    for r in so_far:
        if r.user_id not in users:
            users.add(r.user_id)
            unique_users.append(r.user)
    answered = [w for w in requests if w.answer is not None and w.answered_at is not None and w.answered_at <= at]
    photos = [r.photo for r in so_far if r.photo] + [w.photo for w in answered if w.photo]

    # The status at that time: "new" until a team is sent or the incident is closed.
    status = STATUS_NEW
    for m in moments:
        if m.at > at:
            break
        if m.kind == ASSIGNED:
            status = STATUS_ASSIGNED
        elif m.kind == TEAM_STATUS:
            status = m.data.get("status", status)
        elif m.kind == CLOSED:
            status = m.data.get("status", STATUS_RESOLVED)

    snap = urgency.UrgencySnapshot(
        type=incident.type,
        people_affected=max((r.people_affected or 0 for r in so_far), default=0),
        reports_count=max(len(users), 1),
        witness_yes=sum(1 for w in answered if w.answer == ANSWER_YES),
        witness_no=sum(1 for w in answered if w.answer == ANSWER_NO),
        has_photo=bool(photos),
        photo_levels=tuple(checks[p].level for p in photos if p in checks),
        status=status,
        created_at=incident.created_at,
    )
    # Trust is not stored per moment: the reporters' trust of today is used (it changes a little
    # when an incident is resolved or marked false, so old moments can differ by a point or two).
    trust = sum(u.trust for u in unique_users) / len(unique_users) if unique_users else 50.0
    return snap, trust

