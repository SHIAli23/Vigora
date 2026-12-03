"""Tests for where a report photo probably comes from (our real-vs-AI model + the photo check).

They run without torch and transformers (as on GitHub Actions): classify is replaced by a fake.
"""

from datetime import timedelta

import pytest
from sqlalchemy import select

from app.config import settings
from app.database import SessionLocal, utcnow
from app.models import PhotoOrigin
from app.services import photo_origin
from app.services.photo_check import REASON_REUSED, check_photo
from app.services.photo_origin import (
    GENERATED,
    INTERNET,
    ON_THE_SPOT,
    UNSURE,
    CheckFacts,
    check_facts,
    combine,
)
from tests.conftest import NEAR, POINT, auth, login, send_report, share_location
from tests.test_photo_check import NO_CAMERA, PLOVDIV, camera_exif, image_bytes
from tests.test_witness import connect, witness_questions

# What the photo check finds for a phone photo taken now at the report's point.
ON_SPOT = CheckFacts(has_camera=True, taken_today=True, same_place=True)
NO_CAMERA_FACTS = CheckFacts(reasons_against=(NO_CAMERA,))


# ------------------------------------------------------------------ the rules


@pytest.mark.parametrize(
    ("label", "confidence", "facts", "key", "level"),
    [
        # 1. The model is at least 70% sure: generated, whatever the photo check says.
        ("ai", 0.84, ON_SPOT, GENERATED, "warning"),
        ("ai", 0.70, NO_CAMERA_FACTS, GENERATED, "warning"),
        # 2. Not sure enough of "ai", or "real": the photo check's signs decide.
        ("ai", 0.69, NO_CAMERA_FACTS, INTERNET, "check"),
        ("real", 0.95, NO_CAMERA_FACTS, INTERNET, "check"),
        ("real", 0.95, CheckFacts(True, True, True, (REASON_REUSED,)), INTERNET, "check"),
        # 3. "real" and camera data from today near the report: on the spot.
        ("real", 0.91, ON_SPOT, ON_THE_SPOT, "ok"),
        # 4. Everything else.
        ("ai", 0.6, ON_SPOT, UNSURE, "check"),  # leans to "ai", but not sure enough
        ("real", 0.9, CheckFacts(has_camera=True, taken_today=True), UNSURE, "check"),  # no GPS
        ("real", 0.9, CheckFacts(has_camera=True), UNSURE, "check"),  # no date
        ("real", 0.9, CheckFacts(), UNSURE, "check"),
    ],
)
def test_rules(label, confidence, facts, key, level):
    origin = combine(label, confidence, facts)
    assert (origin.key, origin.level) == (key, level)


def test_without_the_model_the_photo_check_decides():
    assert combine(None, None, NO_CAMERA_FACTS).key == INTERNET
    assert combine(None, None, ON_SPOT).key == ON_THE_SPOT
    assert combine(None, None, CheckFacts(has_camera=True)).key == UNSURE


def test_without_the_model_never_generated():
    for facts in (ON_SPOT, NO_CAMERA_FACTS, CheckFacts(), CheckFacts(reasons_against=(REASON_REUSED,))):
        assert combine(None, None, facts).key != GENERATED


def test_texts_and_reasons():
    internet = combine("real", 0.9, CheckFacts(reasons_against=(NO_CAMERA, REASON_REUSED)))
    assert internet.text == "Вероятно от интернет"
    assert internet.line == f"Вероятно от интернет: {NO_CAMERA}; {REASON_REUSED}"
    assert combine("ai", 0.9, ON_SPOT).text == "Вероятно генерирана снимка"
    assert combine("real", 0.9, ON_SPOT).text == "Снимка от мястото"
    assert combine("real", 0.9, CheckFacts()).text == "Не е сигурно"
    assert combine("ai", 0.84, ON_SPOT).short == "вероятно генерирана"


# --------------------------------------------- facts read from the photo check


def facts_of(content, point=POINT, earlier=()):
    now = utcnow()
    return check_facts(check_photo(content, *point, now, earlier).reasons)


def test_facts_of_a_phone_photo_taken_now_at_the_report():
    taken = utcnow() - timedelta(minutes=5)
    facts = facts_of(image_bytes(exif=camera_exif(taken=taken, gps=POINT)))
    assert facts == ON_SPOT


def test_facts_of_a_photo_without_camera_data():
    assert facts_of(image_bytes()).reasons_against == (NO_CAMERA,)


def test_facts_of_an_old_photo_from_far_away():
    taken = utcnow() - timedelta(days=30)
    facts = facts_of(image_bytes(exif=camera_exif(taken=taken, gps=PLOVDIV)))
    assert facts.has_camera and not facts.taken_today and not facts.same_place
    assert [r.split(" ")[0:2] for r in facts.reasons_against] == [["Направена", "преди"], ["Снимката", "е"]]


def test_facts_of_a_photo_sent_before():
    content = image_bytes()
    first = check_photo(content, *POINT, utcnow())
    assert REASON_REUSED in facts_of(content, earlier=[first.phash]).reasons_against


# ----------------------------------------------------------- with the API


class FakeModel:
    def __init__(self, label="ai", confidence=0.84, error=None):
        self.label, self.confidence, self.error = label, confidence, error
        self.seen: list[bytes] = []

    def __call__(self, content: bytes):
        self.seen.append(content)
        if self.error:
            raise self.error
        return self.label, self.confidence


@pytest.fixture
def model(monkeypatch):
    """Turn the origin model on with a fake. Returns it to set its answer."""
    fake = FakeModel()
    monkeypatch.setattr(settings, "photo_origin_enabled", True)
    monkeypatch.setattr(photo_origin, "_libraries_installed", lambda: True)
    monkeypatch.setattr(photo_origin, "classify", fake)
    sent = []

    async def to_operators(event, data):
        sent.append((event, data))

    from app.realtime import manager

    monkeypatch.setattr(manager, "to_operators", to_operators)
    fake.sent = sent
    return fake


def phone_photo(point=POINT):
    taken = utcnow() - timedelta(minutes=5)
    return ("photo.jpg", image_bytes(exif=camera_exif(taken=taken, gps=point)), "image/jpeg")


def plain_photo():
    return ("photo.jpg", image_bytes(), "image/jpeg")


def rows():
    with SessionLocal() as db:
        return db.scalars(select(PhotoOrigin)).all()


def detail(client, incident_id):
    return client.get(f"/api/incidents/{incident_id}", headers=auth(login(client, "operator"))).json()


def report(client, photo):
    response = send_report(client, login(client, "citizen1"), "fire", photo=photo)
    assert response.status_code == 201
    return response.json()["incident_id"]


def test_generated_photo(client, model):
    incident_id = report(client, phone_photo())

    [row] = rows()
    assert (row.label, row.confidence, row.level) == ("ai", 0.84, "warning")
    assert row.text == "Вероятно генерирана снимка"
    assert row.model == settings.photo_origin_model
    body = detail(client, incident_id)
    assert body["photo_origin"] == [
        {
            "name": body["reports"][0]["photo"],
            "level": "warning",
            "key": "generated",
            "text": "Вероятно генерирана снимка",
            "short": "вероятно генерирана",
            "line": "Вероятно генерирана снимка",
            "reasons": [],
            "confidence": 0.84,
            "model_label": "ai",
            "model": settings.photo_origin_model,
        }
    ]
    updates = [data for event, data in model.sent if event == "incident.updated"]
    assert updates and updates[-1]["id"] == incident_id


def test_the_model_sees_the_original_photo_and_only_the_result_is_kept(client, model):
    report(client, phone_photo())

    [original] = model.seen
    assert b"Apple" in original and b"iPhone 15" in original  # the camera data was still there
    [row] = rows()
    saved = (settings.upload_dir / row.name).read_bytes()
    assert b"iPhone 15" not in saved  # the stored photo has no metadata


def test_photo_from_the_spot(client, model):
    model.label, model.confidence = "real", 0.93
    origin = detail(client, report(client, phone_photo()))["photo_origin"][0]
    assert (origin["level"], origin["short"], origin["confidence"]) == ("ok", "снимка от мястото", 0.93)


def test_photo_from_the_internet_shows_the_reasons(client, model):
    model.label, model.confidence = "real", 0.9
    origin = detail(client, report(client, plain_photo()))["photo_origin"][0]
    assert origin["level"] == "check"
    assert origin["text"] == "Вероятно от интернет"
    assert origin["reasons"] == [NO_CAMERA]
    assert origin["confidence"] is None  # not based on the model's answer
    assert rows()[0].text == f"Вероятно от интернет: {NO_CAMERA}"


def test_error_does_not_break_the_report(client, model, caplog):
    model.error = RuntimeError("model could not be loaded")
    incident_id = report(client, phone_photo())

    assert rows() == []
    assert "Photo origin check failed" in caplog.text
    # The line from the photo check alone is still shown.
    origin = detail(client, incident_id)["photo_origin"][0]
    assert (origin["short"], origin["model_label"]) == ("снимка от мястото", None)


def test_nothing_runs_when_disabled(client, monkeypatch):
    fake = FakeModel(error=AssertionError("must not be called"))
    monkeypatch.setattr(photo_origin, "classify", fake)
    monkeypatch.setattr(photo_origin, "_libraries_installed", lambda: True)
    assert settings.photo_origin_enabled is False

    incident_id = report(client, plain_photo())

    assert fake.seen == []
    assert rows() == []
    [origin] = detail(client, incident_id)["photo_origin"]
    assert (origin["short"], origin["confidence"], origin["model"]) == ("вероятно от интернет", None, None)


def test_nothing_runs_without_the_libraries(client, monkeypatch):
    fake = FakeModel(error=AssertionError("must not be called"))
    monkeypatch.setattr(settings, "photo_origin_enabled", True)
    monkeypatch.setattr(photo_origin, "_libraries_installed", lambda: False)
    monkeypatch.setattr(photo_origin, "classify", fake)

    report(client, plain_photo())
    assert fake.seen == [] and rows() == []


def test_report_without_photo(client, model):
    incident_id = send_report(client, login(client, "citizen1"), "fire").json()["incident_id"]
    assert model.seen == [] and rows() == []
    assert detail(client, incident_id)["photo_origin"] == []


def test_witness_photo_too(client, model):
    model.label, model.confidence = "real", 0.9
    with connect(client, "citizen2") as ws:
        share_location(ws, *NEAR)
        send_report(client, login(client, "citizen1"), "fire", POINT)
        question = witness_questions(ws)[0]

    response = client.post(
        f"/api/witness/{question['request_id']}",
        data={"answer": "yes"},
        files={"photo": phone_photo(NEAR)},
        headers=auth(login(client, "citizen2")),
    )

    assert response.status_code == 200
    [row] = rows()
    body = detail(client, question["incident_id"])
    assert body["photo_origin"][0]["name"] == body["witness_photos"][0] == row.name
    assert body["photo_origin"][0]["short"] == "снимка от мястото"
