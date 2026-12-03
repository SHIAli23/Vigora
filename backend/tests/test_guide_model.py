"""Tests for the guide's language model. They run without torch: the generator is replaced by a fake."""

import json
import time

import pytest
from sqlalchemy import select

from app.config import settings
from app.database import SessionLocal
from app.models import GuideAnalysis
from app.services import guide_model
from app.services.guide_model import build_prompt, first_json_object, parse_output
from tests.conftest import auth, login, send_report

GOOD = {
    "situations": ["chest_pain"],
    "facts": {"conscious": "да", "breathing_hard": "не"},
    "missing_questions": ["breathing"],
    "summary": "Мъж с болка в гърдите.",
}


# ------------------------------------------------------------------ the prompt


def test_prompt_has_the_type_text_answers_and_allowed_keys():
    prompt = build_prompt("medical", "  Баща ми се хвана   за сърцето ", {"conscious": "yes"})
    assert "Тип на сигнала: Медицински случай" in prompt
    assert "Баща ми се хвана за сърцето" in prompt
    assert "- Човекът в съзнание ли е? да" in prompt
    assert "- chest_pain: Болка в гърдите" in prompt
    assert "- car_fire:" not in prompt  # only the situations of this type
    assert "- breathing: Човекът диша ли?" in prompt
    assert "САМО един JSON обект" in prompt


def test_long_text_is_cut():
    assert "x" * guide_model.TEXT_MAX in build_prompt("other", "x" * 5000, {})
    assert "x" * (guide_model.TEXT_MAX + 1) not in build_prompt("other", "x" * 5000, {})


# ------------------------------------------------------------------ reading the answer


def test_json_with_text_around_it():
    raw = 'Ето отговора:\n```json\n' + json.dumps(GOOD, ensure_ascii=False) + '\n```\nНадявам се да помогне {'
    assert first_json_object(raw) == GOOD
    result = parse_output(raw, "medical")
    assert result.situations == ("chest_pain",)
    assert result.facts == {"conscious": "yes", "breathing_hard": "no"}
    assert result.open_questions == ("breathing",)
    assert result.summary == "Мъж с болка в гърдите."
    assert result.source == "model" and result.steps == ()


def test_the_first_valid_object_wins():
    assert first_json_object('{broken {"situations": ["seizure"]} {"x": 1}') == {"situations": ["seizure"]}
    assert first_json_object("[1, 2] no object here") is None


def test_unknown_keys_and_values_are_dropped():
    raw = json.dumps(
        {
            "situations": ["flood", "car_fire", "chest_pain", "seizure", "burn"],  # car_fire: not medical
            "facts": {"address": "да", "conscious": "може би", "breathing": "НЕ", "weapon": 1},
            "missing_questions": ["what_is_your_name", "breathing", "conscious"],
            "steps": ["Дайте му аспирин."],  # the model never writes steps
            "summary": "x" * 500,
        },
        ensure_ascii=False,
    )
    result = parse_output(raw, "medical")
    assert result.situations == ("chest_pain", "seizure")  # at most two
    assert result.facts == {"breathing": "no"}
    assert result.open_questions == ("conscious",)  # breathing is known now
    assert len(result.summary) == 160
    assert result.steps == ()


@pytest.mark.parametrize(
    "raw",
    ["", "Не знам.", "{", '{"situations": "chest_pain"}', '{"situations": ["flood"], "facts": {"x": "да"}}', "null"],
)
def test_broken_output_gives_nothing(raw):
    assert parse_output(raw, "medical") is None


# ------------------------------------------------------------------ with the API


class FakeGenerator:
    def __init__(self, output=None, delay=0.0, error=None):
        self.output = json.dumps(GOOD, ensure_ascii=False) if output is None else output
        self.delay, self.error = delay, error
        self.prompts: list[str] = []

    def __call__(self, prompt: str) -> str:
        self.prompts.append(prompt)
        if self.delay:
            time.sleep(self.delay)
        if self.error:
            raise self.error
        return self.output


@pytest.fixture
def model(monkeypatch):
    """Turn the guide model on with a fake generator. Returns it, with the operators' messages in .sent."""
    fake = FakeGenerator()
    monkeypatch.setattr(settings, "guide_model_enabled", True)
    monkeypatch.setattr(guide_model, "_libraries_installed", lambda: True)
    monkeypatch.setattr(guide_model, "_generate", fake)
    from app import notify

    sent = []

    async def guide_updated(views):
        sent.append(views["bg"])  # one view per language; the Bulgarian one is checked

    monkeypatch.setattr(notify, "guide_updated", guide_updated)
    fake.sent = sent
    return fake


def report(client, text, type_="medical"):
    response = send_report(client, login(client, "citizen1"), type_, description=text)
    assert response.status_code == 201
    return response.json()


def guide_of(client, incident_id):
    return client.get(f"/api/incidents/{incident_id}/guide", headers=auth(login(client, "operator"))).json()


def analyses(source):
    with SessionLocal() as db:
        return db.scalars(select(GuideAnalysis).where(GuideAnalysis.source == source)).all()


def test_model_result_is_stored_merged_and_sent(client, model):
    body = report(client, "Баща ми се хвана за гърдите и не диша")
    # The citizen gets the rules' steps at once.
    assert body["guide"]["situations"] == ["Човек не диша", "Болка в гърдите"]

    [row] = analyses("model")
    assert json.loads(row.situations) == ["chest_pain"]
    assert json.loads(row.facts) == {"conscious": "yes", "breathing_hard": "no"}
    assert json.loads(row.missing_questions) == ["breathing"]
    assert row.summary == "Мъж с болка в гърдите."
    assert len(analyses("rules")) == 1

    view = guide_of(client, body["incident_id"])
    assert view["source_label"] == "автоматичен анализ"
    assert [s["key"] for s in view["situations"]] == ["chest_pain"]  # the model wins the situation
    assert [f["key"] for f in view["flags"]] == ["not_breathing"]  # the rules' flag stays
    assert view["summary"] == "Мъж с болка в гърдите."
    assert model.sent and model.sent[-1]["source_label"] == "автоматичен анализ"


def test_model_runs_again_after_an_answer(client, model):
    incident_id = report(client, "Жена припадна")["incident_id"]
    operator = auth(login(client, "operator"))
    asked = client.post(f"/api/incidents/{incident_id}/guide/questions", json={"key": "breathing"}, headers=operator)
    question_id = next(q for q in asked.json()["questions"] if q["key"] == "breathing")["asked"]["id"]

    citizen = auth(login(client, "citizen1"))
    assert client.post(f"/api/guide/questions/{question_id}", json={"answer": "no"}, headers=citizen).status_code == 200
    assert len(model.prompts) == 2
    assert "- Човекът диша ли? не" in model.prompts[1]
    assert len(analyses("model")) == 2


def test_broken_output_keeps_the_rules_only(client, model):
    model.output = "Съжалявам, не мога да помогна."
    incident_id = report(client, "Жена припадна")["incident_id"]
    assert analyses("model") == []
    view = guide_of(client, incident_id)
    assert view["source_label"] == "по ключови думи"
    assert [s["key"] for s in view["situations"]] == ["unconscious"]
    assert model.sent == []


def test_timeout_keeps_the_rules_only(client, model, monkeypatch, caplog):
    monkeypatch.setattr(settings, "guide_model_timeout_s", 0.2)
    model.delay = 1.0
    incident_id = report(client, "Жена припадна")["incident_id"]
    assert analyses("model") == []
    assert guide_of(client, incident_id)["source_label"] == "по ключови думи"
    assert "took longer than" in caplog.text


def test_an_error_keeps_the_rules_only(client, model, caplog):
    model.error = RuntimeError("out of memory")
    body = report(client, "Жена припадна")
    assert analyses("model") == []
    assert guide_of(client, body["incident_id"])["source_label"] == "по ключови думи"
    assert "Guide model failed" in caplog.text


def test_an_older_model_answer_is_not_used_after_new_rules(client, model):
    incident_id = report(client, "Жена припадна")["incident_id"]
    assert guide_of(client, incident_id)["source_label"] == "автоматичен анализ"
    model.output = "нищо"  # the next model run gives nothing usable
    send_report(client, login(client, "citizen2"), "medical", description="Лежи на земята")
    view = guide_of(client, incident_id)
    assert view["source_label"] == "по ключови думи"  # the old model answer is out of date


def test_nothing_runs_when_disabled(client, monkeypatch):
    fake = FakeGenerator(error=AssertionError("must not be called"))
    monkeypatch.setattr(guide_model, "_libraries_installed", lambda: True)
    monkeypatch.setattr(guide_model, "_generate", fake)
    assert settings.guide_model_enabled is False

    incident_id = report(client, "Жена припадна")["incident_id"]
    assert fake.prompts == []
    assert analyses("model") == []
    assert guide_of(client, incident_id)["source_label"] == "по ключови думи"


def test_nothing_runs_without_the_libraries(client, monkeypatch):
    fake = FakeGenerator(error=AssertionError("must not be called"))
    monkeypatch.setattr(settings, "guide_model_enabled", True)
    monkeypatch.setattr(guide_model, "_libraries_installed", lambda: False)
    monkeypatch.setattr(guide_model, "_generate", fake)
    report(client, "Жена припадна")
    assert fake.prompts == [] and analyses("model") == []
