"""Tests for reading chat replies with the guide's language model. They run without torch: the
generator is replaced by a fake."""

import json
import time

import pytest
from sqlalchemy import select

from app.config import settings
from app.database import SessionLocal
from app.models import GuideAnalysis, GuideMessage, GuideQuestion
from app.services import guide_chat, guide_model
from app.services.guide_chat import ACK_ANSWER, ACK_TEXT, CALL_112
from app.services.guide_model import build_reply_prompt, parse_reply, safe_ack
from tests.conftest import auth, login, send_report
from tests.test_witness import connect, events_until_pong

# ------------------------------------------------------------------ the prompt and the output


def test_the_prompt_has_the_question_its_options_and_what_is_known():
    prompt = build_reply_prompt("medical", "breathing", "  гърдите му   се движат ", {"conscious": "no"})
    assert "Последен въпрос към гражданина: Човекът диша ли?" in prompt
    assert "yes: да, no: не, unknown: не знам" in prompt
    assert "- Човекът в съзнание ли е? не" in prompt
    assert "гърдите му се движат" in prompt
    assert "- chest_pain: Болка в гърдите" in prompt and "- car_fire:" not in prompt
    assert "САМО един JSON обект" in prompt
    assert "Последен въпрос към гражданина: (няма)" in build_reply_prompt("medical", None, "x", {})


def test_good_json_is_used():
    raw = 'Ето:\n```json\n' + json.dumps(
        {"answer": "yes", "facts": {"conscious": "да"}, "situations": ["chest_pain"],
         "ack": "Разбрах, човекът диша и е в съзнание."},
        ensure_ascii=False,
    ) + "\n```"
    reading = parse_reply(raw, "medical", "breathing")
    assert reading.answer == "yes"
    assert reading.facts == {"conscious": "yes"}
    assert reading.situations == ("chest_pain",)
    assert reading.ack == "Разбрах, човекът диша и е в съзнание."


def test_unknown_keys_and_values_are_dropped():
    raw = json.dumps(
        {
            "answer": "maybe",
            "facts": {"address": "да", "weapon": "може би", "bleeding_heavy": "ДА", "breathing": "не", "injured": 1},
            "situations": ["flood", "car_fire", "medical_general", "seizure", "burn", "chest_pain"],
            "steps": ["Дайте му аспирин."],
            "questions": ["Колко е възрастен?"],
            "ack": "Разбрах.",
        },
        ensure_ascii=False,
    )
    reading = parse_reply(raw, "medical", "breathing")
    assert reading.answer == "no"  # "maybe" is not an option; the model put the answer among the facts
    assert reading.facts == {"bleeding_heavy": "yes"}
    assert reading.situations == ("seizure", "burn")  # of this type, no fallback, at most two
    assert not hasattr(reading, "steps") and not hasattr(reading, "questions")
    assert parse_reply("Не знам какво да кажа.", "medical", "breathing") is None
    assert parse_reply('{"answer": "yes"}', "medical", None).answer is None  # no question, no answer


@pytest.mark.parametrize(
    "ack",
    [
        "Дайте му аспирин.",
        "Разбрах, дайте му вода.",
        "Натиснете силно раната.",
        "Направете изкуствено дишане.",
        "Една таблетка ще помогне.",
        "Сложете 5 мг под езика.",
        "Разбрах, човекът е на 70 години.",
        "Вижте https://example.com",
        "Вижте www.example.bg",
        "Диша ли още?",
        "Разбрах " + "много " * 15,
        "x" * 121,
        "",
        None,
        42,
    ],
)
def test_bad_acks_are_rejected(ack):
    assert safe_ack(ack) is None


@pytest.mark.parametrize("ack", ["Разбрах, човекът не диша.", "Разбрах, има хора вътре.", "„Разбрах, той избяга.“"])
def test_calm_acks_pass(ack):
    assert safe_ack(ack) == ack.strip("„“")


# ------------------------------------------------------------------ with the API


class FakeGenerator:
    """Stands in for the model. Takes the same arguments as guide_model._generate."""

    def __init__(self, output=None, delay=0.0, error=None):
        self.output = output if output is not None else "{}"
        self.delay, self.error = delay, error
        self.calls: list[tuple[str, int | None]] = []

    def set(self, **fields):
        self.output = json.dumps(fields, ensure_ascii=False)

    def __call__(self, prompt, max_new_tokens=None):
        self.calls.append((prompt, max_new_tokens))
        if self.delay:
            time.sleep(self.delay)
        if self.error:
            raise self.error
        return self.output


@pytest.fixture
def model(monkeypatch):
    """Turn the guide model on with a fake generator; the report's own analysis gives nothing."""
    fake = FakeGenerator()
    monkeypatch.setattr(settings, "guide_model_enabled", True)
    monkeypatch.setattr(guide_model, "_libraries_installed", lambda: True)
    monkeypatch.setattr(guide_model, "_generate", fake)
    return fake


def report(client, text, type_="medical"):
    response = send_report(client, login(client, "citizen1"), type_, description=text)
    assert response.status_code == 201
    return response.json()


def write(client, report_id, **body):
    return client.post(f"/api/reports/{report_id}/chat", json=body, headers=auth(login(client, "citizen1")))


def operator_messages(client, incident_id):
    return client.get(f"/api/incidents/{incident_id}/chat", headers=auth(login(client, "operator"))).json()["messages"]


def citizen_messages(client, report_id):
    return client.get(f"/api/reports/{report_id}/chat", headers=auth(login(client, "citizen1"))).json()["messages"]


def answers(incident_id):
    with SessionLocal() as db:
        rows = db.scalars(select(GuideQuestion).where(GuideQuestion.incident_id == incident_id)).all()
        return {row.key: row.answer for row in rows}


def test_the_models_answer_and_ack_are_used_when_the_rules_miss(client, model):
    body = report(client, "Жена припадна")
    model.calls.clear()
    model.set(answer="yes", facts={}, situations=[], ack="Разбрах, гърдите ѝ се движат.")
    reply = write(client, body["report_id"], text="Гърдите ѝ се движат").json()["messages"]

    [(prompt, tokens)] = model.calls
    assert tokens == guide_model.CHAT_MAX_NEW_TOKENS and "Гърдите ѝ се движат" in prompt
    assert reply[0]["kind"] == "answer" and reply[0]["question_key"] == "breathing"
    assert reply[1]["text"] == "Разбрах, гърдите ѝ се движат."
    assert len(reply) == 2  # the model leads the conversation: no question list after its reply
    assert answers(body["incident_id"]) == {"breathing": "yes"}

    # The operator sees what the model understood; the citizen doesn't get that label.
    by_id = {m["id"]: m for m in operator_messages(client, body["incident_id"])}
    assert by_id[reply[0]["id"]]["understood_label"] == "автоматично разбрано"
    assert by_id[reply[1]["id"]]["understood_label"] == "автоматично разбрано"
    assert "understood_label" not in citizen_messages(client, body["report_id"])[-1]


def test_the_rules_answer_wins_and_the_models_facts_and_situation_are_added(client, model):
    body = report(client, "Жена припадна")
    model.set(answer="yes", facts={"head_injury": "да", "breathing": "да"}, situations=["fall_injury"],
              ack="Разбрах, не диша и си удари главата.")
    reply = write(client, body["report_id"], text="не диша, удари си главата").json()["messages"]
    assert answers(body["incident_id"]) == {"breathing": "no", "head_injury": "yes"}  # the rules' "no" wins
    assert [m["kind"] for m in reply][:2] == ["answer", "notice"]
    assert "steps" in [m["kind"] for m in reply]  # a new situation: new steps from the list
    with SessionLocal() as db:
        latest = db.scalars(select(GuideAnalysis).where(GuideAnalysis.source == "model")
                            .order_by(GuideAnalysis.id.desc())).first()
    assert json.loads(latest.situations) == ["fall_injury"]


def test_a_bad_ack_is_replaced_by_the_fixed_one(client, model):
    body = report(client, "Жена припадна")
    model.set(answer="yes", facts={}, situations=[], ack="Дайте ѝ една таблетка аспирин.")
    reply = write(client, body["report_id"], text="мърда си ръцете").json()["messages"]
    assert reply[1]["text"] == ACK_ANSWER
    with SessionLocal() as db:
        assert db.get(GuideMessage, reply[1]["id"]).understood_by is None


def test_a_slow_model_gets_the_rules_reply_at_once(client, model, monkeypatch):
    monkeypatch.setattr(guide_chat, "MODEL_WAIT_S", 0.1)
    body = report(client, "Жена припадна")
    model.delay = 0.5
    model.set(answer="yes", facts={}, situations=[], ack="Разбрах, диша.")
    started = time.perf_counter()
    reply = write(client, body["report_id"], text="мърда си ръцете").json()["messages"]
    assert [(m["kind"], m["text"]) for m in reply] == [("text", "мърда си ръцете"), ("text", ACK_TEXT)]
    assert time.perf_counter() - started < 5
    # Late, the model found only an ordinary answer: nothing is added and the question stays open.
    after = citizen_messages(client, body["report_id"])
    assert [m["id"] for m in after][-2:] == [m["id"] for m in reply]
    assert answers(body["incident_id"]) == {}


def test_a_late_danger_flag_adds_one_message(client, model, monkeypatch):
    monkeypatch.setattr(guide_chat, "MODEL_WAIT_S", 0.1)
    body = report(client, "Жена припадна")
    model.delay = 0.5
    model.set(answer=None, facts={"bleeding_heavy": "да"}, situations=[], ack="Разбрах, кърви.")
    with connect(client, "operator") as operator:
        reply = write(client, body["report_id"], text="навсякъде е червено").json()["messages"]
        sent = events_until_pong(operator)
    assert [m["text"] for m in reply] == ["навсякъде е червено", ACK_TEXT]

    after = citizen_messages(client, body["report_id"])
    assert len(after) == 3 + len(reply) + 2  # the opening three, the reply, then the notice and the steps
    late, card = after[-2], after[-1]
    assert (late["role"], late["kind"], late["text"]) == ("assistant", "notice", CALL_112)
    assert (card["kind"], card["text"]) == ("steps", "Силно кървене: какво да направите")
    assert answers(body["incident_id"]) == {"bleeding_heavy": "yes"}
    [danger] = [m["data"] for m in sent if m["event"] == "guide_danger"]
    assert danger["flags"] == [{"key": "heavy_bleeding", "label": "Силно кървене"}]
    marked = {m["id"]: m["understood_label"] for m in operator_messages(client, body["incident_id"])}
    assert marked[late["id"]] == "автоматично разбрано"
    assert marked[reply[0]["id"]] == "автоматично разбрано"


def test_a_late_new_situation_adds_new_steps(client, model, monkeypatch):
    monkeypatch.setattr(guide_chat, "MODEL_WAIT_S", 0.1)
    body = report(client, "Жена припадна")
    model.delay = 0.5
    model.set(answer=None, facts={}, situations=["seizure"], ack="Разбрах.")
    write(client, body["report_id"], text="цялата трепери на земята")
    late = citizen_messages(client, body["report_id"])[-1]
    assert late["kind"] == "steps" and late["text"] == "Гърч: какво да направите"  # its own card


def test_a_model_error_keeps_the_rules_reply(client, model):
    body = report(client, "Жена припадна")
    model.error = RuntimeError("out of memory")
    response = write(client, body["report_id"], text="не")
    assert response.status_code == 200
    assert answers(body["incident_id"]) == {"breathing": "no"}  # the rules still read it


def test_without_the_model_only_the_rules_read(client, monkeypatch):
    fake = FakeGenerator(error=AssertionError("must not be called"))
    monkeypatch.setattr(guide_model, "_libraries_installed", lambda: True)
    monkeypatch.setattr(guide_model, "_generate", fake)
    assert settings.guide_model_enabled is False
    body = report(client, "Жена припадна")
    reply = write(client, body["report_id"], text="гърдите ѝ се движат").json()["messages"]
    # Not an answer the rules know; the rules may still pick a situation from a word ("гърд").
    assert reply[0]["text"] == "гърдите ѝ се движат" and reply[0]["kind"] == "text"
    assert fake.calls == []


def test_a_tap_never_asks_the_model_about_the_text(client, model):
    body = report(client, "Жена припадна")
    model.calls.clear()
    write(client, body["report_id"], question_key="breathing", option="yes")
    # Only the usual analysis of the whole incident runs, not the chat reading.
    assert all(tokens is None for _, tokens in model.calls)
