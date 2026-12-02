"""Tests for the chat behind the situation guide: the rules, the flow, danger, permissions and the operator."""

import pytest
from sqlalchemy import select

from app.database import SessionLocal
from app.models import GuideMessage, GuideQuestion, Incident
from app.services import guide_chat
from app.services.guide import GuideResult, analyse_rules
from app.services.guide_chat import (
    ACK_ANSWER,
    ACK_TEXT,
    CALL_112,
    CLOSING,
    OPENING,
    next_question,
    opening_drafts,
    read_answer,
    read_answer_rules,
)
from tests.conftest import auth, login, send_report
from tests.test_witness import connect, events_until_pong


def result_with(open_questions, facts=None) -> GuideResult:
    return GuideResult("rules", ("medical_general",), facts or {}, (), ("Стъпка.",), tuple(open_questions))


# ------------------------------------------------------------------ pure functions


@pytest.mark.parametrize(
    ("key", "text", "option"),
    [
        ("breathing", "не", "no"),
        ("breathing", "Не мисля", "no"),
        ("breathing", "да, диша", "yes"),
        ("breathing", "Да!", "yes"),
        ("breathing", "не знам", "unknown"),
        ("breathing", "не съм сигурна", "unknown"),
        ("breathing", "мисля, че не диша", "no"),  # the question's own keyword
        ("injured", "има, един човек", "yes"),
        ("injured", "няма", "no"),
        ("bleeding_heavy", "кърви силно от ръката", "yes"),
        ("breathing", "да, но не", None),  # both: not clear
        ("breathing", "лежи на пейката", None),
        ("breathing", "данни", None),  # "да" only as a whole word
        ("substance_known", "не знам", None),  # "unknown" is not allowed for this question
    ],
)
def test_free_text_is_read_against_the_question(key, text, option):
    assert read_answer_rules(key, text) == option


def test_the_text_reader_is_used_only_when_the_rules_give_nothing(monkeypatch):
    calls = []

    class Reader:
        def read_answer(self, question_key, options, text):
            calls.append((question_key, options, text))
            return "maybe" if "пейка" in text else "yes"

    monkeypatch.setattr(guide_chat, "text_reader", Reader())
    assert read_answer("breathing", "не") == "no" and calls == []
    assert read_answer("breathing", "гърдите му се движат") == "yes"
    assert read_answer("breathing", "лежи на пейката") is None  # not an allowed option
    assert calls[0] == ("breathing", ["yes", "no", "unknown"], "гърдите му се движат")


def test_next_question_puts_danger_first_and_stops_after_four():
    result = result_with(["conscious", "head_injury", "breathing", "can_move", "injured", "safe_now"])
    assert next_question(result, []) == "breathing"  # can raise "not breathing"
    assert next_question(result, ["breathing"]) == "conscious"
    assert next_question(result, ["breathing"], skip={"conscious"}) == "head_injury"
    assert next_question(result, ["breathing", "conscious", "head_injury", "can_move"]) is None
    assert next_question(result_with([]), []) is None


def test_opening_has_a_fixed_line_the_steps_and_the_first_question():
    result = analyse_rules("medical", "Жена припадна")
    drafts = opening_drafts(result)
    assert [(d.role, d.kind) for d in drafts] == [
        ("assistant", "text"), ("assistant", "steps"), ("assistant", "question")
    ]
    assert drafts[0].text == OPENING
    assert drafts[1].steps == list(result.steps)
    assert drafts[2].question_key == "breathing"
    assert [o["label"] for o in drafts[2].options] == ["да", "не", "не знам"]

    nothing_open = opening_drafts(result_with([]))
    assert nothing_open[-1].text == CLOSING


# ------------------------------------------------------------------ the API


def report(client, text, type_="medical", user="citizen1"):
    response = send_report(client, login(client, user), type_, description=text)
    assert response.status_code == 201
    return response.json()


def chat(client, report_id, user="citizen1"):
    return client.get(f"/api/reports/{report_id}/chat", headers=auth(login(client, user)))


def write(client, report_id, user="citizen1", **body):
    return client.post(f"/api/reports/{report_id}/chat", json=body, headers=auth(login(client, user)))


def messages(client, report_id, user="citizen1"):
    response = chat(client, report_id, user)
    assert response.status_code == 200
    return response.json()["messages"]


def operator_chat(client, incident_id):
    return client.get(f"/api/incidents/{incident_id}/chat", headers=auth(login(client, "operator")))


def guide_of(client, incident_id):
    return client.get(f"/api/incidents/{incident_id}/guide", headers=auth(login(client, "operator"))).json()


def answers(incident_id):
    with SessionLocal() as db:
        rows = db.scalars(select(GuideQuestion).where(GuideQuestion.incident_id == incident_id)).all()
        return {row.key: row.answer for row in rows}


def events(incident_id):
    with SessionLocal() as db:
        return [e.text for e in db.get(Incident, incident_id).events]


def test_a_report_opens_the_chat(client):
    body = report(client, "Жена припадна")
    chat_messages = messages(client, body["report_id"])
    assert [(m["role"], m["kind"]) for m in chat_messages] == [
        ("assistant", "text"), ("assistant", "steps"), ("assistant", "question")
    ]
    assert chat_messages[0]["text"] == "Сигналът ви е при 112."
    assert chat_messages[1]["steps"] == body["guide"]["steps"]
    question = chat_messages[2]
    assert question["question_key"] == "breathing" and question["text"] == "Човекът диша ли?"
    assert question["waiting"] is True
    assert [o["key"] for o in question["options"]] == ["yes", "no", "unknown"]
    # The assistant's question is only in the chat: the operator can still send it.
    assert client.get("/api/guide/questions", headers=auth(login(client, "citizen1"))).json() == []


def test_a_tap_is_stored_like_an_answer_and_the_next_question_follows(client):
    body = report(client, "Жена припадна")
    response = write(client, body["report_id"], question_key="breathing", option="yes")
    assert response.status_code == 200
    reply = response.json()["messages"]
    assert [(m["role"], m["kind"], m["text"]) for m in reply] == [
        ("citizen", "answer", "да"),
        ("assistant", "text", ACK_ANSWER),
        ("assistant", "question", "Удари ли си главата?"),
    ]
    assert answers(body["incident_id"]) == {"breathing": "yes"}
    assert "Отговор: Човекът диша ли? – да" in events(body["incident_id"])
    breathing = next(q for q in guide_of(client, body["incident_id"])["questions"] if q["key"] == "breathing")
    assert breathing["status"] == "answered"

    # The same question can't be answered twice, and a key that wasn't asked can't be tapped.
    assert write(client, body["report_id"], question_key="breathing", option="no").status_code == 409
    assert write(client, body["report_id"], question_key="weapon", option="no").status_code == 409
    assert write(client, body["report_id"], question_key="head_injury", option="maybe").status_code == 422


@pytest.mark.parametrize(("text", "option"), [("не", "no"), ("не мисля", "no"), ("да, диша", "yes")])
def test_free_text_answers_are_understood(client, text, option):
    body = report(client, "Жена припадна")
    reply = write(client, body["report_id"], text=text).json()["messages"]
    assert reply[0] == reply[0] | {"role": "citizen", "kind": "answer", "text": text, "question_key": "breathing"}
    assert ACK_ANSWER in [m["text"] for m in reply]
    assert (CALL_112 in [m["text"] for m in reply]) == (option == "no")  # "not breathing" is a danger
    assert answers(body["incident_id"]) == {"breathing": option}
    with SessionLocal() as db:
        assert db.scalars(select(GuideQuestion)).one().answer_text == text


def test_free_text_that_is_not_an_answer_keeps_the_question_open(client):
    body = report(client, "Жена припадна")
    reply = write(client, body["report_id"], text="Лежи на пейката до спирката").json()["messages"]
    assert [(m["kind"], m["text"]) for m in reply] == [
        ("text", "Лежи на пейката до спирката"), ("text", ACK_TEXT)
    ]
    assert answers(body["incident_id"]) == {}
    waiting = [m for m in messages(client, body["report_id"]) if m["kind"] == "question" and m["waiting"]]
    assert [m["question_key"] for m in waiting] == ["breathing"]


def test_new_steps_only_when_the_situation_changed(client):
    body = report(client, "Жена лежи на земята")
    first = write(client, body["report_id"], question_key="breathing", option="yes").json()["messages"]
    assert "steps" not in [m["kind"] for m in first]
    second = write(client, body["report_id"], text="не, не реагира").json()["messages"]
    assert second[0]["question_key"] == "conscious"
    assert answers(body["incident_id"])["conscious"] == "no"
    # "unconscious" was already the situation; the steps are the same.
    assert "steps" not in [m["kind"] for m in second]


def test_after_four_questions_the_closing_line_comes(client):
    body = report(client, "Катастрофа, човек падна и удари главата", type_="accident")
    asked = []
    for _ in range(4):
        waiting = [m for m in messages(client, body["report_id"]) if m["kind"] == "question" and m["waiting"]]
        [question] = waiting
        asked.append(question["question_key"])
        reply = write(client, body["report_id"], question_key=question["question_key"], option="unknown")
        assert reply.status_code == 200
    assert len(set(asked)) == 4
    last = reply.json()["messages"]
    assert last[-1] == last[-1] | {"role": "assistant", "kind": "text", "text": CLOSING}
    assert guide_of(client, body["incident_id"])["open_questions"]  # questions were still open

    # More text: a thank you, but no new question and no second closing line.
    again = write(client, body["report_id"], text="Дойде линейка").json()["messages"]
    assert [m["text"] for m in again] == ["Дойде линейка", ACK_TEXT]
    all_messages = messages(client, body["report_id"])
    assert len([m for m in all_messages if m["role"] == "assistant" and m["kind"] == "question"]) == 4
    assert [m["text"] for m in all_messages].count(CLOSING) == 1


def test_a_danger_answer_adds_the_notice_and_tells_the_operators(client):
    body = report(client, "Жена припадна")
    with connect(client, "operator") as operator:
        reply = write(client, body["report_id"], text="не диша").json()["messages"]
        sent = events_until_pong(operator)
    assert [m["kind"] for m in reply][:2] == ["answer", "notice"]
    assert reply[1]["text"] == "Обадете се на 112 веднага, ако още не сте."
    [danger] = [m["data"] for m in sent if m["event"] == "guide_danger"]
    assert danger == {
        "incident_id": body["incident_id"],
        "report_id": body["report_id"],
        "flags": [{"key": "not_breathing", "label": "Възможно не диша"}],
    }
    assert any(m["event"] == "chat_message" for m in sent)
    assert any(m["event"] == "guide_updated" for m in sent)
    assert "Опасност по думите на подателя: Възможно не диша" in events(body["incident_id"])
    assert {"key": "not_breathing", "label": "Възможно не диша"} in guide_of(client, body["incident_id"])["flags"]


def test_danger_words_in_any_text_count_and_the_notice_is_written_once(client):
    body = report(client, "Жена припадна")
    reply = write(client, body["report_id"], text="Кърви силно от главата").json()["messages"]
    assert [m["kind"] for m in reply][:2] == ["text", "notice"]  # not an answer to "breathing"
    assert answers(body["incident_id"]) == {"bleeding_heavy": "yes"}

    again = write(client, body["report_id"], question_key="breathing", option="no").json()["messages"]
    assert "notice" not in [m["kind"] for m in again]
    assert [m["text"] for m in messages(client, body["report_id"])].count(CALL_112) == 1


def test_permissions(client):
    body = report(client, "Жена припадна")
    rid, iid = body["report_id"], body["incident_id"]
    assert chat(client, rid, user="citizen2").status_code == 404
    assert write(client, rid, user="citizen2", text="здравейте").status_code == 404
    assert write(client, rid, user="citizen2", question_key="breathing", option="no").status_code == 404
    assert chat(client, 99999).status_code == 404
    with SessionLocal() as db:
        assert db.scalars(select(GuideMessage).where(GuideMessage.role == "citizen")).all() == []

    operator = auth(login(client, "operator"))
    citizen = auth(login(client, "citizen1"))
    assert client.get(f"/api/reports/{rid}/chat", headers=operator).status_code == 403
    assert client.get(f"/api/incidents/{iid}/chat", headers=citizen).status_code == 403
    assert client.post(f"/api/incidents/{iid}/chat", json={"report_id": rid, "text": "x"},
                       headers=citizen).status_code == 403


def test_the_message_body_is_checked(client):
    rid = report(client, "Жена припадна")["report_id"]
    assert write(client, rid, text="x" * 501).status_code == 422
    assert write(client, rid, text="   ").status_code == 422
    assert write(client, rid, question_key="breathing").status_code == 422
    assert write(client, rid, question_key="breathing", option="no", text="не").status_code == 422
    assert write(client, rid, text="x" * 500).status_code == 200


def test_citizen_messages_are_rate_limited(client, monkeypatch):
    from app.routers.chat import limiter

    monkeypatch.setattr(limiter, "max_count", 2)
    rid = report(client, "Жена припадна")["report_id"]
    assert write(client, rid, text="едно").status_code == 200
    assert write(client, rid, text="две").status_code == 200
    assert write(client, rid, text="три").status_code == 429


def test_closed_incident_takes_no_messages(client):
    body = report(client, "Жена припадна")
    operator = auth(login(client, "operator"))
    assert client.post(f"/api/incidents/{body['incident_id']}/resolve", json={}, headers=operator).status_code == 200
    assert write(client, body["report_id"], text="още съм тук").status_code == 409
    assert client.post(f"/api/incidents/{body['incident_id']}/chat", json={"report_id": body["report_id"], "text": "x"},
                       headers=operator).status_code == 409
    assert chat(client, body["report_id"]).status_code == 200  # reading still works


def test_operator_messages_and_questions_appear_in_the_citizens_chat(client):
    body = report(client, "Жена припадна")
    rid, iid = body["report_id"], body["incident_id"]
    operator = auth(login(client, "operator"))

    with connect(client, "citizen1") as citizen:
        sent = client.post(f"/api/incidents/{iid}/chat", json={"report_id": rid, "text": "  Идваме,  останете  там. "},
                           headers=operator)
        assert sent.status_code == 201
        assert client.post(f"/api/incidents/{iid}/guide/questions", json={"key": "head_injury"},
                           headers=operator).status_code == 201
        live = [m["data"] for m in events_until_pong(citizen) if m["event"] == "chat_message"]
    assert [(m["role"], m["kind"], m["text"]) for m in live] == [
        ("operator", "text", "Идваме, останете там."),
        ("operator", "question", "Удари ли си главата?"),
    ]
    assert "author_id" not in live[0]  # the citizen doesn't see which operator wrote
    assert "Съобщение до подателя: Идваме, останете там." in events(iid)

    # A tap in the chat answers the operator's question; the old list has nothing left.
    reply = write(client, rid, question_key="head_injury", option="yes").json()["messages"]
    assert reply[0]["kind"] == "answer"
    assert client.get("/api/guide/questions", headers=auth(login(client, "citizen1"))).json() == []
    with SessionLocal() as db:
        assert db.scalars(select(GuideQuestion)).one().answer == "yes"

    # Too long, empty, or a report from another incident.
    assert client.post(f"/api/incidents/{iid}/chat", json={"report_id": rid, "text": "x" * 301},
                       headers=operator).status_code == 422
    assert client.post(f"/api/incidents/{iid}/chat", json={"report_id": rid, "text": "   "},
                       headers=operator).status_code == 422
    other = report(client, "Пожар в сградата", type_="fire", user="citizen2")
    assert client.post(f"/api/incidents/{iid}/chat", json={"report_id": other["report_id"], "text": "x"},
                       headers=operator).status_code == 422


def test_the_operator_sees_every_report_of_the_incident(client):
    first = report(client, "Жена припадна")
    second = report(client, "Жена лежи на земята", user="citizen2")
    assert first["incident_id"] == second["incident_id"]
    write(client, first["report_id"], text="да")
    view = operator_chat(client, first["incident_id"]).json()
    assert view["reports"] == [{"id": first["report_id"], "number": 1}, {"id": second["report_id"], "number": 2}]
    by_report = {m["report_id"] for m in view["messages"]}
    assert by_report == {first["report_id"], second["report_id"]}
    citizen_answer = next(m for m in view["messages"] if m["role"] == "citizen")
    assert citizen_answer["report_number"] == 1 and citizen_answer["author_id"] is not None
    # The second reporter isn't asked what the first one already answered.
    second_questions = [m["question_key"] for m in messages(client, second["report_id"], "citizen2")
                        if m["kind"] == "question"]
    assert second_questions == ["breathing"]  # asked before the first answer came
    assert len(messages(client, first["report_id"])) < len(view["messages"])


def test_answers_through_the_old_endpoint_show_up_in_the_chat(client):
    body = report(client, "Жена припадна")
    operator = auth(login(client, "operator"))
    view = client.post(f"/api/incidents/{body['incident_id']}/guide/questions", json={"key": "breathing"},
                       headers=operator).json()
    question_id = next(q for q in view["questions"] if q["key"] == "breathing")["asked"]["id"]
    with connect(client, "operator") as op:
        response = client.post(f"/api/guide/questions/{question_id}", json={"answer": "no", "text": "лежи"},
                               headers=auth(login(client, "citizen1")))
        sent = events_until_pong(op)
    assert response.status_code == 200
    chat_messages = messages(client, body["report_id"])
    assert [(m["role"], m["kind"], m["text"]) for m in chat_messages[-2:]] == [
        ("citizen", "answer", "не: лежи"), ("assistant", "notice", CALL_112)
    ]
    # Both the assistant's and the operator's "breathing" questions are answered now.
    assert not any(m["waiting"] for m in chat_messages if m["kind"] == "question")
    assert any(m["event"] == "guide_danger" for m in sent)


def test_push_for_an_operator_message_when_the_citizen_is_not_connected(client, monkeypatch):
    from app import notify

    sent = []
    monkeypatch.setattr(notify.push, "push_enabled", lambda: True)
    monkeypatch.setattr(notify.push, "queue", lambda user_id, payload: sent.append((user_id, payload)))
    body = report(client, "Жена припадна")
    assert sent == []  # the assistant's lines don't go out as push
    response = client.post(f"/api/incidents/{body['incident_id']}/chat",
                           json={"report_id": body["report_id"], "text": "Идваме"},
                           headers=auth(login(client, "operator")))
    assert response.status_code == 201
    [(_, payload)] = sent
    assert payload["body"] == "Идваме" and payload["tag"] == f"chat-{body['report_id']}"
