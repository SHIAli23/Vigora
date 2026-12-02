"""Tests for free chat with the guide: late details, questions to the operator and the model's advice.
They run without torch: the generator is replaced by a fake (see test_guide_chat_model)."""

import json

import pytest

from app.config import settings
from app.database import SessionLocal
from app.models import Incident
from app.services import guide_chat
from app.services.guide_chat import (
    ACK_STEPS,
    ACK_TEXT,
    CALL_112,
    CLOSING,
    OFF_TOPIC,
    OPERATOR_WILL_ANSWER,
    is_off_topic,
    is_question,
)
from app.services.guide_model import build_reply_prompt, parse_reply, safe_advice
from tests.test_guide_chat_model import citizen_messages, model, operator_messages, report, write  # noqa: F401

GOOD_ADVICE = "Не местете ръката и я подпрете така, както е. Не му давайте храна, вода или лекарства."


def events(incident_id):
    with SessionLocal() as db:
        return [e.text for e in db.get(Incident, incident_id).events]


def guide_of(client, incident_id):
    from tests.conftest import auth, login

    return client.get(f"/api/incidents/{incident_id}/guide", headers=auth(login(client, "operator"))).json()


# ------------------------------------------------------------------ the advice check


@pytest.mark.parametrize(
    "advice",
    [
        GOOD_ADVICE,
        "Останете при човека и ми кажете, ако нещо се промени.",
        "Излезте навън и не се връщайте вътре. Затворете вратата след себе си.",
        "Притиснете раната силно с чиста кърпа и не я махайте.",
        "Разбирам. Диша ли още?",  # a short question back is part of a conversation
        "Ако спре да диша, обадете се веднага на 112.",  # 112 is the one number allowed
    ],
)
def test_calm_first_aid_advice_passes(advice):
    assert safe_advice(advice) == advice


@pytest.mark.parametrize(
    "advice",
    [
        "Дайте му аспирин.",  # a medicine
        "Дайте му лекарство за болка.",  # a medicine, not forbidden in the sentence
        "Сложете две таблетки под езика.",  # a dose word
        "Изчакайте 5 минути и проверете пак.",  # a number
        "Вероятно има инфаркт, останете при него.",  # a diagnosis
        "Това е инсулт.",  # a diagnosis
        "Дайте му вода да пие.",  # an action first aid warns against
        "Извадете ножа от раната.",
        "Наместете ръката внимателно.",
        "Сложете лед директно на изгореното.",
        "Намажете с масло.",
        "Вижте www.example.bg за повече.",  # a link
        "Едно. Две. Три. Четири. Пет. Шест.",  # more than five sentences
        "Останете " + "при него " * 60,  # too long
        "",
        None,
        ["не", "текст"],
    ],
)
def test_unsafe_advice_is_dropped(advice):
    assert safe_advice(advice) is None


def test_parse_keeps_safe_advice_and_drops_the_rest(monkeypatch):
    good = parse_reply(json.dumps({"advice": GOOD_ADVICE}, ensure_ascii=False), "medical", None)
    assert good.advice == GOOD_ADVICE
    bad = parse_reply(json.dumps({"advice": "Дайте му аспирин."}, ensure_ascii=False), "medical", None)
    assert bad.advice is None
    monkeypatch.setattr(settings, "guide_chat_advice", False)
    assert parse_reply(json.dumps({"advice": GOOD_ADVICE}, ensure_ascii=False), "medical", None).advice is None


def test_the_prompt_has_everything_said_so_far_and_the_steps():
    prompt = build_reply_prompt(
        "medical", None, "Какво да правя?", {}, "Мъж падна на спирката\nи има счупена ръка", ["Не го местете."]
    )
    assert "Мъж падна на спирката и има счупена ръка" in prompt
    assert "- Не го местете." in prompt
    assert '"advice"' in prompt and "без лекарства, без дози" in prompt


@pytest.mark.parametrize(
    ("text", "asks"),
    [
        ("Какво да правя като има счупена ръка", True),
        ("Може ли да го преместя", True),
        ("Диша ли?", True),
        ("Дойде линейка", False),
        ("И има счупена ръка", False),
    ],
)
def test_questions_are_recognised(text, asks):
    assert is_question(text) is asks


# ------------------------------------------------------------------ without the model


def test_a_question_goes_to_the_operator_without_the_model(client):
    body = report(client, "Мъж не диша на спирката")
    reply = write(client, body["report_id"], text="Какво да правя сега?").json()["messages"]
    assert [m["text"] for m in reply][:2] == ["Какво да правя сега?", OPERATOR_WILL_ANSWER]
    assert "Въпрос от подателя: Какво да правя сега?" in events(body["incident_id"])

    plain = write(client, body["report_id"], text="Дойде линейка").json()["messages"]
    assert plain[1]["text"] == ACK_TEXT


def test_a_detail_that_comes_later_changes_the_situation_and_the_steps(client):
    body = report(client, "Нещо стана на улицата", type_="other")
    assert [s["key"] for s in guide_of(client, body["incident_id"])["situations"]] == ["other_general"]

    reply = write(client, body["report_id"], text="жената падна и си счупи ръката").json()["messages"]
    steps = [m for m in reply if m["kind"] == "steps"]
    assert steps and steps[0]["text"] == "Падане или нараняване: какво да направите"
    assert reply[1]["text"] == ACK_STEPS
    assert "fall_injury" in [s["key"] for s in guide_of(client, body["incident_id"])["situations"]]


def test_danger_said_later_in_the_chat_raises_the_flag(client):
    body = report(client, "Нещо стана на улицата", type_="other")
    write(client, body["report_id"], text="човекът е затиснат под колата")
    flags = [f["key"] for f in guide_of(client, body["incident_id"])["flags"]]
    assert "trapped" in flags


# ------------------------------------------------------------------ with the model


def test_the_models_advice_is_shown_and_marked(client, model):  # noqa: F811
    body = report(client, "Мъж падна на спирката")
    model.calls.clear()
    model.set(answer=None, facts={}, situations=[], ack="Разбрах, има счупена ръка.", advice=GOOD_ADVICE)
    reply = write(client, body["report_id"], text="Какво да правя, има счупена ръка?").json()["messages"]

    [(prompt, _)] = model.calls
    assert "Мъж падна на спирката" in prompt  # the description goes in
    kinds = [(m["kind"], m["text"]) for m in reply]
    # One reply, like a conversation: the model's answer, no thank-you bubble and no question list.
    assert kinds[1:] == [("advice", GOOD_ADVICE)]
    assert OPERATOR_WILL_ANSWER not in [m["text"] for m in reply]

    by_id = {m["id"]: m for m in operator_messages(client, body["incident_id"])}
    advice = next(m for m in reply if m["kind"] == "advice")
    assert by_id[advice["id"]]["understood_label"] == "автоматичен съвет"
    assert "understood_label" not in next(m for m in citizen_messages(client, body["report_id"]) if m["kind"] == "advice")


def test_unsafe_advice_falls_back_to_the_operator(client, model):  # noqa: F811
    body = report(client, "Мъж падна на спирката")
    model.set(answer=None, facts={}, situations=[], ack="Разбрах.", advice="Дайте му аспирин.")
    reply = write(client, body["report_id"], text="Какво да му дам за болката?").json()["messages"]
    assert "advice" not in [m["kind"] for m in reply]
    assert OPERATOR_WILL_ANSWER in [m["text"] for m in reply]
    assert "Въпрос от подателя: Какво да му дам за болката?" in events(body["incident_id"])


def test_advice_that_comes_late_is_added(client, model, monkeypatch):  # noqa: F811
    monkeypatch.setattr(guide_chat, "MODEL_WAIT_S", 0.1)
    body = report(client, "Мъж падна на спирката")
    model.delay = 0.5
    model.set(answer=None, facts={}, situations=[], ack="Разбрах.", advice=GOOD_ADVICE)
    reply = write(client, body["report_id"], text="Какво да правя, има счупена ръка?").json()["messages"]
    # The fall steps were shown at the start, so the rules' reply at once is the operator line.
    assert OPERATOR_WILL_ANSWER in [m["text"] for m in reply]
    late = citizen_messages(client, body["report_id"])[-1]
    assert (late["kind"], late["text"]) == ("advice", GOOD_ADVICE)


def test_advice_can_be_turned_off(client, model, monkeypatch):  # noqa: F811
    monkeypatch.setattr(settings, "guide_chat_advice", False)
    body = report(client, "Мъж падна на спирката")
    model.set(answer=None, facts={}, situations=[], ack="Разбрах.", advice=GOOD_ADVICE)
    reply = write(client, body["report_id"], text="Какво да правя?").json()["messages"]
    assert "advice" not in [m["kind"] for m in reply]
    assert OPERATOR_WILL_ANSWER in [m["text"] for m in reply]


# ------------------------------------------------------------------ a conversation, not a form


@pytest.mark.parametrize(
    ("text", "off"),
    [
        ("Какво ще е времето утре?", True),
        ("Кой спечели мача снощи", True),
        ("Дай ми рецепта за баница", True),
        ("Как си?", True),
        ("Детето падна, докато играеше игри", False),  # emergency words win
        ("Какво да правя сега?", False),
        ("той кърви", False),
    ],
)
def test_off_topic_by_the_rules(text, off):
    assert is_off_topic(text) is off


def test_an_off_topic_message_gets_a_polite_no(client):
    body = report(client, "Мъж падна на спирката")
    reply = write(client, body["report_id"], text="Какво ще е времето утре?").json()["messages"]
    assert [(m["kind"], m["text"]) for m in reply] == [("text", "Какво ще е времето утре?"), ("text", OFF_TOPIC)]
    assert "Въпрос от подателя: Какво ще е времето утре?" not in events(body["incident_id"])


def test_the_screenshot_conversation_gets_steps_not_just_thanks(client):
    body = report(client, "Мъж не диша на спирката")
    stopped = write(client, body["report_id"], text="той спря да диша").json()["messages"]
    texts = [m["text"] for m in stopped]
    assert CALL_112 in texts and "Човек не диша: какво да направите" in texts
    assert CLOSING not in texts  # never "that's all" at a critical moment

    bleeding = write(client, body["report_id"], text="той кърви").json()["messages"]
    assert "Силно кървене: какво да направите" in [m["text"] for m in bleeding]

    again = write(client, body["report_id"], text="още кърви").json()["messages"]
    assert "Силно кървене: какво да направите" not in [m["text"] for m in again]  # not the same card twice


def test_a_broken_arm_question_gets_the_injury_steps_without_the_model(client):
    body = report(client, "Мъж не диша на спирката")
    reply = write(client, body["report_id"], text="Какво да правя като има счупена ръка").json()["messages"]
    assert [m["text"] for m in reply][1:3] == [ACK_STEPS, "Падане или нараняване: какво да направите"]


def test_the_model_can_say_off_topic(client, model):  # noqa: F811
    body = report(client, "Мъж падна на спирката")
    model.set(topic="off", answer=None, facts={"injured": "да"}, situations=["seizure"], ack="Да.", advice=GOOD_ADVICE)
    reply = write(client, body["report_id"], text="Кажи ми нещо интересно").json()["messages"]
    assert [(m["kind"], m["text"]) for m in reply] == [("text", "Кажи ми нещо интересно"), ("text", OFF_TOPIC)]


def test_the_model_can_say_call_112(client, model):  # noqa: F811
    body = report(client, "Мъж падна на спирката")
    model.set(topic="on", call_112=True, answer=None, facts={}, situations=[], ack="Разбрах, посинял е.",
              advice="Останете при него и му говорете.")
    reply = write(client, body["report_id"], text="устните му посиняха").json()["messages"]
    kinds = [m["kind"] for m in reply]
    assert kinds[:2] == ["text", "notice"] and "advice" in kinds
    assert "question" not in kinds  # the citizen keeps the floor after a danger
    assert any(e.startswith("Опасност по думите на подателя") for e in events(body["incident_id"]))


def test_the_model_sees_the_conversation(client, model):  # noqa: F811
    body = report(client, "Мъж падна на спирката")
    model.set(answer=None, facts={}, situations=[], ack="Разбрах.", advice="")
    write(client, body["report_id"], text="Ударил си е главата")
    model.calls.clear()
    write(client, body["report_id"], text="А може ли да го обърна?")
    [(prompt, _)] = model.calls
    assert "Гражданин: Ударил си е главата" in prompt and "Помощник: " in prompt
    assert '"topic"' in prompt and '"call_112"' in prompt


def test_a_danger_said_again_still_counts(client):
    body = report(client, "Мъж не диша на спирката")
    reply = write(client, body["report_id"], text="не диша").json()["messages"]
    texts = [m["text"] for m in reply]
    assert CALL_112 in texts and "Човек не диша: какво да направите" in texts


def test_a_new_flag_gets_its_own_acknowledgement(client):
    body = report(client, "Мъж не диша на спирката")
    reply = write(client, body["report_id"], text="не мърда").json()["messages"]
    assert reply[1]["text"] == "Разбрах: възможно в безсъзнание. 112 вижда това."
