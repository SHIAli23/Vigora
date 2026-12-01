"""Tests for the photo check with our trained classifier.

They run without torch and transformers (as on GitHub Actions): classify is replaced by a fake.
"""

import pytest
from sqlalchemy import select

from app.config import settings
from app.database import SessionLocal
from app.models import Incident, PhotoAnalysis
from app.services import photo_analysis, photo_model, reputation, urgency
from app.services.photo_model import match, verdict
from tests.conftest import NEAR, POINT, auth, login, send_report, share_location
from tests.test_photo_check import image_bytes
from tests.test_witness import connect, witness_questions


def photo():
    return ("photo.jpg", image_bytes(), "image/jpeg")


# ------------------------------------------------------------- match rules


@pytest.mark.parametrize(
    ("report_type", "label", "confidence", "expected"),
    [
        ("fire", "fire", 0.92, True),
        ("accident", "accident", 0.75, True),
        ("fire", "normal", 0.9, False),
        ("accident", "normal", 0.6, False),  # exactly the minimum counts as sure
        ("fire", "accident", 0.95, False),  # shows the other kind of incident
        ("accident", "fire", 0.8, False),
        ("fire", "fire", 0.59, None),  # below the minimum: not sure
        ("accident", "normal", 0.4, None),
        ("medical", "fire", 0.95, None),  # other report types are never compared
        ("other", "normal", 0.99, None),
    ],
)
def test_match_rules(report_type, label, confidence, expected):
    assert match(report_type, label, confidence).matches is expected


def test_match_keeps_the_description_for_other_report_types():
    result = match("medical", "fire", 0.95)
    assert result.matches is None
    assert result.description == "снимката показва пожар"


def test_match_descriptions():
    assert match("fire", "fire", 0.9).description == "снимката показва пожар"
    assert match("fire", "normal", 0.9).description == "снимката не показва нищо опасно"
    assert match("fire", "accident", 0.3).description == "не е сигурно, по-скоро катастрофа"


def test_minimum_confidence_comes_from_settings(monkeypatch):
    monkeypatch.setattr(settings, "photo_model_min_confidence", 0.95)
    assert match("fire", "fire", 0.9).matches is None


def test_verdict_words():
    assert verdict("fire", True) == "съвпада"
    assert verdict("fire", False) == "не съвпада"
    assert verdict("accident", None) == "не е сигурно"
    assert verdict("medical", None) == ""


def test_classes_match_the_training_classes():
    assert photo_model.CLASSES == ("fire", "accident", "normal")
    assert photo_model.LABELS_BG == {"fire": "пожар", "accident": "катастрофа", "normal": "нищо опасно"}
    assert photo_model.CONFIRMS_INCIDENT == {"fire": "fire", "accident": "accident", "normal": None}


# ------------------------------------------------------------ availability


def test_off_by_default():
    assert settings.photo_model_enabled is False
    assert photo_model.is_available() is False


def test_needs_the_libraries_even_when_enabled(monkeypatch):
    monkeypatch.setattr(settings, "photo_model_enabled", True)
    monkeypatch.setattr(photo_model, "_libraries_installed", lambda: False)
    assert photo_model.is_available() is False


# ------------------------------------------------------ the background job


class FakeModel:
    """Stands in for photo_model.classify and records the calls."""

    def __init__(self, label="fire", confidence=0.92, error=None):
        self.label, self.confidence, self.error = label, confidence, error
        self.calls = 0

    def __call__(self, content: bytes):
        self.calls += 1
        assert content[:3] == b"\xff\xd8\xff"  # the saved JPEG
        if self.error:
            raise self.error
        return self.label, self.confidence


@pytest.fixture
def model(monkeypatch):
    """Turn the photo check on with a fake model. Returns a function to set its answer."""
    fake = FakeModel()
    monkeypatch.setattr(settings, "photo_model_enabled", True)
    monkeypatch.setattr(photo_model, "_libraries_installed", lambda: True)
    monkeypatch.setattr(photo_model, "classify", fake)

    sent = []

    async def to_operators(event, data):
        sent.append((event, data))

    monkeypatch.setattr(photo_analysis.manager, "to_operators", to_operators)
    fake.sent = sent
    return fake


def analyses():
    with SessionLocal() as db:
        return db.scalars(select(PhotoAnalysis)).all()


def events(incident_id):
    with SessionLocal() as db:
        return [e.text for e in db.get(Incident, incident_id).events]


def detail(client, incident_id):
    token = login(client, "operator")
    return client.get(f"/api/incidents/{incident_id}", headers=auth(token)).json()


def test_matching_photo_is_saved_with_event_and_operators_are_told(client, model):
    response = send_report(client, login(client, "citizen1"), "fire", photo=photo())

    assert response.status_code == 201
    incident_id = response.json()["incident_id"]
    assert model.calls == 1

    [row] = analyses()
    assert (row.label, row.confidence, row.matches) == ("fire", 0.92, True)
    assert row.description == "снимката показва пожар"
    assert row.model == settings.photo_model_id
    assert "Проверка на снимката: снимката показва пожар (92%) (съвпада)" in events(incident_id)

    updates = [data for event, data in model.sent if event == "incident.updated"]
    assert updates and updates[-1]["id"] == incident_id
    assert updates[-1]["photo_mismatch"] is False


def test_detail_shows_the_result_per_photo(client, model):
    incident_id = send_report(client, login(client, "citizen1"), "fire", photo=photo()).json()[
        "incident_id"
    ]
    body = detail(client, incident_id)
    name = body["reports"][0]["photo"]
    assert body["photo_analysis"] == [
        {
            "name": name,
            "label": "fire",
            "label_bg": "пожар",
            "confidence": 0.92,
            "matches": True,
            "verdict": "съвпада",
            "description": "снимката показва пожар",
        }
    ]


def test_photo_that_does_not_match_is_marked(client, model):
    model.label, model.confidence = "normal", 0.88
    incident_id = send_report(client, login(client, "citizen1"), "accident", photo=photo()).json()[
        "incident_id"
    ]

    assert analyses()[0].matches is False
    assert (
        "Проверка на снимката: снимката не показва нищо опасно (88%) (не съвпада)"
        in events(incident_id)
    )
    body = detail(client, incident_id)
    assert body["photo_mismatch"] is True
    assert body["photo_analysis"][0]["verdict"] == "не съвпада"


def test_unsure_result(client, model):
    model.confidence = 0.41
    incident_id = send_report(client, login(client, "citizen1"), "fire", photo=photo()).json()[
        "incident_id"
    ]
    assert analyses()[0].matches is None
    assert "Проверка на снимката: не е сигурно, по-скоро пожар (41%) (не е сигурно)" in events(
        incident_id
    )
    assert detail(client, incident_id)["photo_mismatch"] is False


def test_other_report_type_only_describes_the_photo(client, model):
    incident_id = send_report(client, login(client, "citizen1"), "medical", photo=photo()).json()[
        "incident_id"
    ]
    row = analyses()[0]
    assert row.matches is None
    assert "Проверка на снимката: снимката показва пожар (92%)" in events(incident_id)
    assert detail(client, incident_id)["photo_analysis"][0]["verdict"] == ""


def test_urgency_does_not_change(client, model):
    model.label, model.confidence = "normal", 0.99
    incident_id = send_report(client, login(client, "citizen1"), "fire", photo=photo()).json()[
        "incident_id"
    ]
    with SessionLocal() as db:
        incident = db.get(Incident, incident_id)
        trust = reputation.average_trust(incident)
        with_result = urgency.calculate(incident, trust, incident.created_at).score
        db.query(PhotoAnalysis).delete()
        db.commit()
        db.expire_all()
        incident = db.get(Incident, incident_id)
        without_result = urgency.calculate(incident, trust, incident.created_at).score
    assert with_result == without_result


def test_error_does_not_break_the_report(client, model, caplog):
    model.error = RuntimeError("model could not be loaded")
    response = send_report(client, login(client, "citizen1"), "fire", photo=photo())

    assert response.status_code == 201
    incident_id = response.json()["incident_id"]
    assert analyses() == []
    assert not any(text.startswith("Проверка на снимката") for text in events(incident_id))
    assert "Photo check with the model failed" in caplog.text
    assert detail(client, incident_id)["photo_analysis"] == []


def test_report_without_photo_is_not_checked(client, model):
    send_report(client, login(client, "citizen1"), "fire")
    assert model.calls == 0
    assert analyses() == []


def test_nothing_runs_when_disabled(client, monkeypatch):
    fake = FakeModel(error=AssertionError("must not be called"))
    monkeypatch.setattr(photo_model, "classify", fake)
    monkeypatch.setattr(photo_model, "_libraries_installed", lambda: True)
    assert settings.photo_model_enabled is False

    response = send_report(client, login(client, "citizen1"), "fire", photo=photo())

    assert response.status_code == 201
    assert fake.calls == 0
    assert analyses() == []
    body = detail(client, response.json()["incident_id"])
    assert body["photo_analysis"] == []
    assert body["photo_mismatch"] is False


def test_nothing_runs_without_the_libraries(client, monkeypatch):
    fake = FakeModel(error=AssertionError("must not be called"))
    monkeypatch.setattr(settings, "photo_model_enabled", True)
    monkeypatch.setattr(photo_model, "_libraries_installed", lambda: False)
    monkeypatch.setattr(photo_model, "classify", fake)

    assert send_report(client, login(client, "citizen1"), "fire", photo=photo()).status_code == 201
    assert fake.calls == 0
    assert analyses() == []


def test_witness_photo_is_checked_too(client, model):
    model.label, model.confidence = "normal", 0.9
    with connect(client, "citizen2") as ws:
        share_location(ws, *NEAR)
        send_report(client, login(client, "citizen1"), "fire", POINT)
        question = witness_questions(ws)[0]

    response = client.post(
        f"/api/witness/{question['request_id']}",
        data={"answer": "yes"},
        files={"photo": photo()},
        headers=auth(login(client, "citizen2")),
    )

    assert response.status_code == 200
    [row] = analyses()
    assert row.matches is False
    body = detail(client, question["incident_id"])
    assert body["photo_analysis"][0]["name"] == body["witness_photos"][0]
    assert body["photo_mismatch"] is True
