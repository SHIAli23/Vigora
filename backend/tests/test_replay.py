"""Tests for the incident replay (GET /api/incidents/{id}/replay) and the urgency snapshot."""

import json
import random
from datetime import datetime, timedelta

import pytest

from app.database import SessionLocal
from app.models import STATUS_ASSIGNED, STATUS_NEW, Incident, User
from app.rules import get_type
from app.services import reputation, urgency
from app.services.photo_check import LEVEL_WARNING
from app.services.photos import incident_photo_checks
from app.services.replay import approximate_point, classify, short_name
from tests.conftest import NEAR, POINT, auth, login, send_report, share_location
from tests.test_witness import connect, witness_questions

# Three witnesses near the report; their real positions must never appear in the replay.
WITNESSES = {"citizen2": NEAR, "citizen3": (42.6958, 23.3302), "citizen4": (42.6949, 23.3281)}
ANSWERS = {"citizen2": "yes", "citizen3": "yes", "citizen4": "no"}


# ------------------------------------------------------------------ the scripted incident


def scripted_incident(client) -> int:
    """2 reports, 3 witness answers, assigned, on scene, resolved by the team. Returns the incident id."""
    with connect(client, "citizen2") as w2, connect(client, "citizen3") as w3, connect(client, "citizen4") as w4:
        sockets = {"citizen2": w2, "citizen3": w3, "citizen4": w4}
        for name, ws in sockets.items():
            share_location(ws, *WITNESSES[name])
        first = send_report(client, login(client, "citizen1"), "medical", POINT, description="Мъж лежи на земята")
        assert first.status_code == 201
        incident_id = first.json()["incident_id"]
        questions = {name: witness_questions(ws)[0] for name, ws in sockets.items()}

    second = send_report(client, login(client, "citizen5"), "medical", NEAR, description="Не диша")
    assert second.json()["incident_id"] == incident_id and second.json()["merged"] is True

    for name, value in ANSWERS.items():
        response = client.post(
            f"/api/witness/{questions[name]['request_id']}", data={"answer": value}, headers=auth(login(client, name))
        )
        assert response.status_code == 200, response.text

    operator = auth(login(client, "operator"))
    teams = client.get("/api/teams", headers=operator).json()
    med1 = next(t for t in teams if t["name"].startswith("Линейка 1"))
    assert client.post(f"/api/incidents/{incident_id}/assign", json={"team_id": med1["id"]},
                       headers=operator).status_code == 200
    team = auth(login(client, "med1"))
    assert client.post("/api/teams/me/status", json={"status": "on_scene"}, headers=team).status_code == 200
    assert client.post("/api/teams/me/status", json={"status": "resolved"}, headers=team).status_code == 200
    return incident_id


def replay_of(client, incident_id):
    response = client.get(f"/api/incidents/{incident_id}/replay", headers=auth(login(client, "operator")))
    assert response.status_code == 200, response.text
    return response.json()


def test_moments_in_order_with_their_data(client):
    incident_id = scripted_incident(client)
    replay = replay_of(client, incident_id)
    moments = replay["moments"]

    assert [m["kind"] for m in moments] == [
        "report", "witness_asked", "report_merged",
        "witness_answer", "witness_answer", "witness_answer",
        "assigned", "team_status", "closed",
    ]
    times = [m["t"] for m in moments]
    assert times == sorted(times) and times[0] == 0
    assert all(m["level_label"] in ("Критичен", "Висок", "Среден", "Нисък") for m in moments)

    report, asked, merged = moments[0], moments[1], moments[2]
    assert report["text"] == "Нов сигнал: Медицински случай"
    assert (report["lat"], report["lng"]) == POINT and report["reporter"].endswith(".")
    assert asked["text"] == "Изпратен въпрос до 3 души наблизо" and asked["count"] == 3
    assert (merged["lat"], merged["lng"]) == NEAR

    answers = moments[3:6]
    assert sorted(a["answer"] for a in answers) == ["no", "yes", "yes"]
    assert all(a["approximate"] is True and a["distance_m"] > 0 for a in answers)

    assigned, on_scene, closed = moments[6], moments[7], moments[8]
    assert assigned["text"].startswith("Назначен: Линейка 1") and assigned["team_id"] is not None
    assert on_scene["status"] == "on_scene" and on_scene["team_id"] == assigned["team_id"]
    assert closed["status"] == "resolved" and closed["team_id"] == assigned["team_id"]

    basics = replay["incident"]
    assert basics["status"] == "resolved" and basics["closed_at"] is not None
    assert basics["witness_radius_m"] == get_type("medical").witness_radius_m
    [team] = replay["teams"]
    assert team["team_id"] == assigned["team_id"] and team["approximate"] is True
    assert team["start_from"] == "base"
    assert (team["start"]["lat"], team["start"]["lng"]) != (basics["lat"], basics["lng"])


def test_level_rises_after_the_second_report_and_follows_the_answers(client):
    moments = replay_of(client, scripted_incident(client))["moments"]
    first, merged = moments[0], moments[2]
    assert (first["level"], first["level_label"]) == ("medium", "Среден")
    assert merged["score"] > first["score"]
    assert (merged["level"], merged["level_label"]) == ("high", "Висок")

    yes_answers = [m for m in moments if m["kind"] == "witness_answer" and m["answer"] == "yes"]
    no_answer = next(m for m in moments if m["kind"] == "witness_answer" and m["answer"] == "no")
    assert yes_answers[0]["score"] > merged["score"]  # a confirmation adds points
    before_no = moments[moments.index(no_answer) - 1]
    assert no_answer["score"] < before_no["score"]  # a "no" takes points away


def test_last_moment_of_an_open_incident_matches_the_live_queue(client):
    response = send_report(client, login(client, "citizen1"), "fire", POINT)
    incident_id = response.json()["incident_id"]
    send_report(client, login(client, "citizen2"), "fire", NEAR)
    last = replay_of(client, incident_id)["moments"][-1]
    with SessionLocal() as db:
        incident = db.get(Incident, incident_id)
        at = datetime.fromisoformat(last["time"].removesuffix("Z"))
        live = urgency.calculate(incident, reputation.average_trust(incident), at)
    assert (last["score"], last["level"]) == (live.score, live.level)


def points_in(value):
    """Every {"lat": ..., "lng": ...} pair anywhere in the JSON."""
    if isinstance(value, dict):
        found = [(value["lat"], value["lng"])] if "lat" in value and "lng" in value else []
        return found + [p for v in value.values() for p in points_in(v)]
    if isinstance(value, list):
        return [p for v in value for p in points_in(v)]
    return []


def test_no_witness_ids_names_or_locations(client):
    incident_id = scripted_incident(client)
    replay = replay_of(client, incident_id)
    text = json.dumps(replay, ensure_ascii=False)
    points = {(round(lat, 6), round(lng, 6)) for lat, lng in points_in(replay)}
    with SessionLocal() as db:
        witnesses = [db.query(User).filter_by(username=name).one() for name in WITNESSES]
        reporters = [db.query(User).filter_by(username=name).one() for name in ("citizen1", "citizen5")]
    for key in ('"user_id"', '"user"', '"username"', '"request_id"', '"full_name"'):
        assert key not in text
    for user in witnesses:
        assert user.full_name not in text
        assert user.full_name.split()[0] not in text  # witnesses are not named at all
    # The witnesses' real positions never appear as a point (citizen2 stood at NEAR, where citizen5
    # reported, so that point is the report's, not the witness's).
    for lat, lng in list(WITNESSES.values())[1:]:
        assert (round(lat, 6), round(lng, 6)) not in points
    answers = [m for m in replay["moments"] if m["kind"] == "witness_answer"]
    assert all((m["lat"], m["lng"]) not in [tuple(p) for p in WITNESSES.values()] for m in answers)
    for user in reporters:
        assert user.full_name not in text  # only the first name and an initial
        assert short_name(user.full_name) in text


def test_events_without_data_are_kept(client):
    incident_id = send_report(client, login(client, "citizen1"), "medical", POINT).json()["incident_id"]
    with SessionLocal() as db:
        incident = db.get(Incident, incident_id)
        from app.services.incidents import add_event

        add_event(incident, "Бележка, добавена ръчно", incident.created_at + timedelta(minutes=1))
        db.commit()
    moments = replay_of(client, incident_id)["moments"]
    assert moments[-1]["kind"] == "other" and moments[-1]["text"] == "Бележка, добавена ръчно"
    assert moments[-1]["t"] == 60


def test_permissions(client):
    incident_id = send_report(client, login(client, "citizen1"), "medical", POINT).json()["incident_id"]
    url = f"/api/incidents/{incident_id}/replay"
    for user in ("citizen1", "med1"):
        assert client.get(url, headers=auth(login(client, user))).status_code == 403
    assert client.get(url).status_code == 401
    operator = auth(login(client, "operator"))
    assert client.get("/api/incidents/999999/replay", headers=operator).status_code == 404
    assert client.get(url, headers=operator).status_code == 200  # open incidents work too


# ------------------------------------------------------------------ small pieces


def test_classify_reads_the_fixed_wording():
    teams = ["Линейка 1 — Пирогов", "Линейка 10"]
    assert classify("Нов сигнал: Пожар", teams)[0] == "report"
    assert classify("Обединен дублиран сигнал (общо 2 подателя)", teams)[0] == "report_merged"
    assert classify("Повторен сигнал от същия човек (не се брои отново)", teams)[0] == "report_merged"
    assert classify("Свидетел на 120 м потвърди", teams)[0] == "witness_answer"
    assert classify("Назначен: Линейка 10", teams) == ("assigned", {"team_name": "Линейка 10"})
    assert classify("Линейка 10: екипът е на място", teams) == (
        "team_status", {"team_name": "Линейка 10", "status": "on_scene"}
    )
    assert classify("Линейка 1 — Пирогов: приключен", teams)[0] == "closed"
    assert classify("Маркиран като фалшив сигнал", teams) == ("closed", {"status": "false_report"})
    assert classify("Проверка на снимката: снимката показва пожар (92%)", teams)[0] == "photo_check"
    assert classify("Нещо друго", teams)[0] == "other"


def test_short_name_and_approximate_point():
    assert short_name("Иван Петров") == "Иван П."
    assert short_name("Мария") == "Мария"
    assert short_name("") == "Гражданин"
    a = approximate_point(42.6955, 23.329, 250, seed=7)
    assert a == approximate_point(42.6955, 23.329, 250, seed=7)  # repeatable
    assert a["approximate"] is True and 0 <= a["bearing_deg"] < 360
    from app.services.geo import distance_m

    assert abs(distance_m(42.6955, 23.329, a["lat"], a["lng"]) - 250) < 2  # the real distance


# ------------------------------------------------------------------ the urgency refactor


def old_calculate(incident, avg_trust, now):
    """The urgency formula exactly as it was before the snapshot refactor (copied, frozen)."""
    u = urgency
    parts = []
    incident_type = get_type(incident.type)
    parts.append((f"Тип: {incident_type.label}", incident_type.base_score))
    people = incident.people_affected or 0
    if people > 0:
        parts.append((f"Засегнати хора: {people}", u.PER_PERSON * min(people, u.MAX_PEOPLE)))
    confirmations = max((incident.reports_count or 1) - 1, 0) + (incident.witness_yes or 0)
    if confirmations > 0:
        parts.append((f"Потвърждения: {confirmations}", u.PER_CONFIRMATION * min(confirmations, u.MAX_CONFIRMATIONS)))
    if incident.has_photo:
        checks = incident_photo_checks(incident)
        if checks and all(check.level == LEVEL_WARNING for check in checks):
            parts.append(("Снимката е съмнителна", 0))
        else:
            parts.append(("Има снимка", u.PHOTO_BONUS))
    if incident.status == STATUS_NEW and incident.created_at is not None:
        minutes = max((now - incident.created_at).total_seconds() / 60, 0)
        wait_points = min(minutes * u.PER_MINUTE_WAITING, u.MAX_WAIT_POINTS)
        if wait_points >= 1:
            parts.append((f"Чака {int(minutes)} мин", wait_points))
    denials = incident.witness_no or 0
    if denials > 0:
        parts.append((f"Отхвърляния от свидетели: {denials}", -u.PER_DENIAL * denials))
    trust_points = (avg_trust - 50) / u.TRUST_DIVISOR
    if abs(trust_points) >= 1:
        parts.append(("Репутация на подателите", trust_points))
    score = max(round(sum(points for _, points in parts)), 0)
    breakdown = [{"label": label, "points": round(points)} for label, points in parts]
    return urgency.Urgency(score=score, level=urgency.level_for(score), breakdown=breakdown)


def plain(breakdown):
    """The breakdown without the keys added for the clients' languages."""
    return [{"label": part["label"], "points": part["points"]} for part in breakdown]


@pytest.mark.parametrize("seed", range(200))
def test_the_formula_gives_the_same_results_as_before(seed):
    rng = random.Random(seed)
    created = datetime(2026, 6, 1, 12, 0)
    incident = Incident(
        type=rng.choice(["medical", "fire", "violence", "accident", "suspicious", "other"]),
        people_affected=rng.choice([0, 0, 1, 3, 8, None]),
        reports_count=rng.choice([1, 1, 2, 5, 9, None]),
        witness_yes=rng.choice([0, 0, 1, 4, None]),
        witness_no=rng.choice([0, 0, 1, 3, None]),
        has_photo=rng.choice([True, False]),
        status=rng.choice([STATUS_NEW, STATUS_NEW, STATUS_ASSIGNED, "resolved"]),
        created_at=rng.choice([created, None]),
    )
    now = created + timedelta(minutes=rng.choice([0, 1, 5, 30, 90]))
    trust = rng.choice([50.0, 20.0, 80.0, 47.0, 100.0])
    new, old = urgency.calculate(incident, trust, now), old_calculate(incident, trust, now)
    assert (new.score, new.level, plain(new.breakdown)) == (old.score, old.level, old.breakdown)


def test_the_formula_matches_before_on_real_incidents_with_photos(client):
    from tests.test_photo_check import NO_CAMERA, image_bytes  # noqa: F401 - a plain photo needs a check

    for photo in (None, ("p.jpg", image_bytes(), "image/jpeg")):
        extra = {"photo": photo} if photo else {}
        incident_id = send_report(client, login(client, "citizen1"), "fire", POINT, **extra).json()["incident_id"]
        with SessionLocal() as db:
            incident = db.get(Incident, incident_id)
            trust = reputation.average_trust(incident)
            later = incident.created_at + timedelta(minutes=12)
            new, old = urgency.calculate(incident, trust, later), old_calculate(incident, trust, later)
        assert (new.score, new.level, plain(new.breakdown)) == (old.score, old.level, old.breakdown)
        client.post(f"/api/incidents/{incident_id}/resolve", json={}, headers=auth(login(client, "operator")))
