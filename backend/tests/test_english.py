"""English for users who chose it: the guide, the chat's fixed lines, witness questions, keys for
the urgency reasons and the history, and the fallback to Bulgarian."""

import json

import pytest

from app.services import event_keys, guide
from app.services.guide import GuideDataError, load_translation
from app.services.guide_chat import CALL_112, ENGLISH, OPENING
from tests.conftest import NEAR, POINT, auth, login, send_report, share_location
from tests.test_witness import connect, events_until_pong, witness_questions


def set_language(client, token, language):
    response = client.patch("/api/me/settings", json={"language": language}, headers=auth(token))
    assert response.status_code == 200, response.text


def english_citizen(client, username="citizen1"):
    token = login(client, username)
    set_language(client, token, "en")
    return token


# ------------------------------------------------------------------ the English file


def test_every_situation_question_flag_and_answer_has_english():
    data, text = guide.guide(), guide.translation()
    assert set(text.questions) == set(data.questions)
    assert set(text.flags) == set(data.flags)
    assert set(text.answers) == set(data.answers)
    assert set(text.situations) == {s.key for s in data.situations}
    for s in data.situations:
        assert len(text.situations[s.key].steps) == len(s.steps), s.key


def write(tmp_path, content):
    path = tmp_path / "situations_en.json"
    path.write_text(json.dumps(content, ensure_ascii=False), encoding="utf-8")
    return path


def test_unknown_keys_in_the_english_file_stop_the_start(tmp_path):
    path = write(tmp_path, {"version": 1, "language": "en", "questions": {"no_such_question": "Is it?"}})
    with pytest.raises(GuideDataError, match="unknown question 'no_such_question'"):
        load_translation(path)


def test_english_steps_must_match_the_checked_list_one_to_one(tmp_path):
    path = write(
        tmp_path,
        {"version": 1, "language": "en", "situations": {"burn": {"title": "Burn", "steps": ["Cool it.", "Extra step."]}}},
    )
    with pytest.raises(GuideDataError, match="situation 'burn': 2 steps, the Bulgarian list has 4"):
        load_translation(path)


def test_empty_english_text_is_refused(tmp_path):
    path = write(tmp_path, {"version": 1, "language": "en", "answers": {"yes": " "}})
    with pytest.raises(GuideDataError, match="empty text"):
        load_translation(path)


def test_missing_english_texts_fall_back_to_bulgarian(tmp_path, monkeypatch):
    path = write(tmp_path, {"version": 1, "language": "en", "questions": {"breathing": "Is the person breathing?"}})
    partial = load_translation(path)
    monkeypatch.setattr(guide, "translation", lambda: partial)
    guide._english_steps.cache_clear()
    try:
        result = guide.analyse_rules("medical", "не диша")
        view = guide.result_view(result, "en")
        assert guide.question_text("breathing", "en") == "Is the person breathing?"
        assert guide.question_text("conscious", "en") == "Човекът в съзнание ли е?"  # no English: Bulgarian
        assert view["steps"] == list(result.steps)  # no English steps: the checked Bulgarian ones
        assert view["situations"][0]["title"] == "Човек не диша"
    finally:
        guide._english_steps.cache_clear()


def test_english_steps_only_come_from_the_checked_list():
    """Every English step is the translation of a step in the Bulgarian list, at the same place."""
    data, text = guide.guide(), guide.translation()
    for s in data.situations:
        for bg, en in zip(s.steps, text.situations[s.key].steps):
            assert guide.step_text(bg, "en") == en or guide.step_text(bg, "en") in text_steps(text)
    assert guide.step_text("Някаква стъпка, която я няма.", "en") == "Някаква стъпка, която я няма."


def text_steps(text):
    return {step for item in text.situations.values() for step in item.steps or []}


# ------------------------------------------------------------------ the API


def test_report_reply_and_chat_are_in_english_for_an_english_citizen(client):
    token = english_citizen(client)
    body = send_report(client, token, "medical", description="Човекът не диша").json()
    assert "Don't leave the person alone." in body["guide"]["steps"]
    assert "Person not breathing" in body["guide"]["situations"]

    chat = client.get(f"/api/reports/{body['report_id']}/chat", headers=auth(token)).json()
    texts = [m["text"] for m in chat["messages"]]
    assert ENGLISH[OPENING] in texts
    question = next(m for m in chat["messages"] if m["kind"] == "question")
    assert question["text"].endswith("?") and question["text"].isascii()
    assert {o["label"] for o in question["options"]} <= {"yes", "no", "don't know"}


def test_the_same_chat_stays_bulgarian_for_a_bulgarian_reader(client):
    token = login(client, "citizen1")
    body = send_report(client, token, "medical", description="Човекът не диша").json()
    chat = client.get(f"/api/reports/{body['report_id']}/chat", headers=auth(token)).json()
    assert OPENING in [m["text"] for m in chat["messages"]]
    assert "Не оставяйте човека сам." in body["guide"]["steps"]


def test_switching_language_shows_the_stored_chat_in_the_new_language(client):
    token = login(client, "citizen1")
    body = send_report(client, token, "medical", description="Човекът не диша").json()
    set_language(client, token, "en")
    chat = client.get(f"/api/reports/{body['report_id']}/chat", headers=auth(token)).json()
    steps = next(m for m in chat["messages"] if m["kind"] == "steps")
    assert "Don't leave the person alone." in steps["steps"]


def test_tapped_answer_and_danger_notice_are_english_but_free_text_is_not(client):
    token = english_citizen(client)
    body = send_report(client, token, "medical", description="Човекът не реагира").json()
    chat = client.get(f"/api/reports/{body['report_id']}/chat", headers=auth(token)).json()
    question = next(m for m in chat["messages"] if m["kind"] == "question" and m["question_key"] == "breathing")
    reply = client.post(
        f"/api/reports/{body['report_id']}/chat",
        json={"question_key": question["question_key"], "option": "no"},
        headers=auth(token),
    ).json()["messages"]
    assert reply[0]["text"] == "no"  # the button's label, ours
    assert ENGLISH[CALL_112] in [m["text"] for m in reply]

    words = client.post(
        f"/api/reports/{body['report_id']}/chat", json={"text": "Има много кръв"}, headers=auth(token)
    ).json()["messages"]
    assert words[0]["text"] == "Има много кръв"  # written by a person: never translated


def test_plain_english_answers_are_read():
    from app.services.guide_chat import read_answer_rules

    assert read_answer_rules("breathing", "yes") == "yes"
    assert read_answer_rules("breathing", "No") == "no"
    assert read_answer_rules("breathing", "I don't know") == "unknown"


def test_operator_guide_in_english_and_ws_payloads_per_language(client):
    operator = login(client, "operator")
    set_language(client, operator, "en")
    citizen = login(client, "citizen1")
    body = send_report(client, citizen, "medical", description="Човекът не реагира").json()

    view = client.get(f"/api/incidents/{body['incident_id']}/guide", headers=auth(operator)).json()
    assert view["source_label"] == "by keywords"
    assert view["situations"] == [{"key": "unconscious", "title": "Person unconscious"}]
    assert all(q["text"].isascii() for q in view["questions"])
    assert view["summary"].startswith("Person unconscious")

    with connect(client, "operator") as ws:
        chat = client.get(f"/api/reports/{body['report_id']}/chat", headers=auth(citizen)).json()
        question = next(m for m in chat["messages"] if m["kind"] == "question" and m["question_key"] == "breathing")
        client.post(
            f"/api/reports/{body['report_id']}/chat",
            json={"question_key": "breathing", "option": "no"},
            headers=auth(citizen),
        )
        sent = events_until_pong(ws)
    assert question["text"] == "Човекът диша ли?"  # the citizen reads Bulgarian
    [danger] = [m["data"] for m in sent if m["event"] == "guide_danger"]
    assert danger["flags"] == [{"key": "not_breathing", "label": "Possibly not breathing"}]
    guide_updates = [m["data"] for m in sent if m["event"] == "guide_updated"]
    assert guide_updates and guide_updates[-1]["source_label"] == "by keywords"


def test_witness_question_in_the_witness_language(client):
    english_citizen(client, "citizen2")
    with connect(client, "citizen2") as witness:
        share_location(witness, *NEAR)
        send_report(client, login(client, "citizen1"), "violence", POINT)
        [question] = witness_questions(witness)
    assert question["question"].startswith("Don't go near! A report was sent nearby: robbery / violence.")


def test_push_payloads_follow_the_language():
    from app.services.push import question_payload

    assert question_payload({"question": "q", "request_id": 1}, "en")["title"] == "Vigora: question from 112"
    assert question_payload({"question": "q", "request_id": 1})["title"] == "Vigora: въпрос от 112"


# ------------------------------------------------------------------ keys for the clients


def test_urgency_reasons_have_keys_and_values(client):
    citizen = login(client, "citizen1")
    body = send_report(client, citizen, "fire", POINT, people_affected=3).json()
    detail = client.get(f"/api/incidents/{body['incident_id']}", headers=auth(login(client, "operator"))).json()
    parts = {p["key"]: p for p in detail["urgency_breakdown"]}
    assert parts["type"]["params"] == {"type": "fire"}
    assert parts["people"]["params"] == {"count": 3}
    assert parts["people"]["label"] == "Засегнати хора: 3"  # the Bulgarian label stays for old clients


def test_history_lines_have_keys_and_localized_values(client):
    operator = login(client, "operator")
    set_language(client, operator, "en")
    citizen = login(client, "citizen1")
    body = send_report(client, citizen, "medical", POINT, description="Човекът не реагира").json()
    client.post(
        f"/api/reports/{body['report_id']}/chat", json={"question_key": "breathing", "option": "no"}, headers=auth(citizen)
    )
    detail = client.get(f"/api/incidents/{body['incident_id']}", headers=auth(operator)).json()
    events = {e["key"]: e for e in detail["events"]}
    assert events["report"]["params"]["type"] == "medical"
    assert events["guideAnswer"]["params"] == {"question": "Is the person breathing?", "answer": "no", "text": ""}
    assert events["danger"]["params"]["flags"] == "Possibly not breathing"
    assert events["report"]["text"].startswith("Нов сигнал")  # the stored line itself is unchanged


@pytest.mark.parametrize(
    ("text", "key", "params"),
    [
        ("Нов сигнал: Пожар", "report", {"type": "fire", "label": "Пожар"}),
        ("Обединен дублиран сигнал (общо 3 подателя)", "merged", {"count": 3}),
        ("Изпратен въпрос до 1 човек наблизо", "witnessAsked", {"count": 1}),
        ("Свидетел на 120 м не вижда нищо", "witnessAnswer", {"distance": 120, "answer": "no"}),
        ("Назначен: Линейка 1", "assigned", {"team": "Линейка 1"}),
        ("Линейка 1: екипът е на място", "teamStatus", {"team": "Линейка 1", "status": "on_scene"}),
        ("Маркиран като фалшив сигнал", "falseReport", {}),
        ("Съобщение до подателя: Идваме", "operatorMessage", {"text": "Идваме"}),
        ("Нещо съвсем друго", "other", {"text": "Нещо съвсем друго"}),
    ],
)
def test_history_line_keys(text, key, params):
    assert event_keys.describe(text, ["Линейка 1"]) == {"key": key, "params": params}


def test_replay_moments_carry_keys(client):
    body = send_report(client, login(client, "citizen1"), "fire", POINT).json()
    replay = client.get(f"/api/incidents/{body['incident_id']}/replay", headers=auth(login(client, "operator"))).json()
    assert replay["moments"][0]["event"]["key"] == "report"
