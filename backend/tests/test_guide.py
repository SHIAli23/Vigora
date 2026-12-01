"""Tests for the situation guide: the list, the rules, merge, and the follow-up question flow."""

import copy
import json

import pytest
from sqlalchemy import select

from app.database import SessionLocal
from app.models import GuideAnalysis, GuideQuestion, Incident
from app.services import guide
from app.services.guide import GUIDE_FILE, GuideDataError, GuideResult, analyse_rules, load_guide, merge
from tests.conftest import auth, login, send_report
from tests.test_witness import connect, events_until_pong

RAW = json.loads(GUIDE_FILE.read_text(encoding="utf-8"))


def write(tmp_path, data):
    path = tmp_path / "situations_bg.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


# ------------------------------------------------------------------ the list


def test_the_list_loads():
    data = load_guide()
    keys = {s.key for s in data.situations}
    for needed in ("unconscious", "not_breathing", "heavy_bleeding", "chest_pain", "seizure", "fall_injury",
                   "burn", "poisoning", "building_fire", "building_smoke", "car_fire", "gas_smell",
                   "road_accident", "people_trapped", "violence_now", "attacker_nearby", "suspicious_object"):
        assert needed in keys, needed
    fallbacks = {t for s in data.situations if s.fallback for t in s.incident_types}
    assert fallbacks == {"medical", "fire", "violence", "accident", "suspicious", "other"}


def test_every_situation_has_short_steps_questions_and_a_source():
    data = load_guide()
    for s in data.situations:
        assert 3 <= len(s.steps) <= 4, s.key
        assert 2 <= len(s.questions) <= 4, s.key
        assert all(len(step) <= 120 for step in s.steps), s.key
        assert s.source
    assert "Следвайте указанията на 112." in data.always_steps
    assert data.answers == {"yes": "да", "no": "не", "unknown": "не знам"}


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda d: d["situations"][0].update(colour="red"), "situations.0.colour: Extra inputs are not permitted"),
        (lambda d: d["situations"][0].pop("steps"), "situations.0.steps: Field required"),
        (lambda d: d["situations"][0]["questions"].append("no_such_question"), "unknown question 'no_such_question'"),
        (lambda d: d["situations"][0]["flags"].append("no_such_flag"), "unknown flag 'no_such_flag'"),
        (lambda d: d["situations"][0].update(incident_types=["flood"]), "unknown incident type 'flood'"),
        (lambda d: d["situations"][0]["keywords"].append("Голяма"), "must be non-empty and lower-case"),
        (lambda d: d["situations"][0].update(steps=["Една.", "Две."]), "at least 3 items"),
        (lambda d: d["questions"]["breathing"]["options"].append("maybe"), "unknown option 'maybe'"),
        (lambda d: d["flags"]["not_breathing"].update(answer="perhaps"), "'perhaps' is not an option"),
        (lambda d: d["situations"].append(copy.deepcopy(d["situations"][0])), "appears twice"),
        (lambda d: [s.update(fallback=False) for s in d["situations"] if s["key"] == "fire_general"],
         "incident type 'fire' needs exactly one fallback"),
        (lambda d: d.pop("answers"), "answers: Field required"),
    ],
)
def test_a_broken_list_gives_a_clear_error(tmp_path, change, message):
    data = copy.deepcopy(RAW)
    change(data)
    with pytest.raises(GuideDataError) as error:
        load_guide(write(tmp_path, data))
    assert message in str(error.value)
    assert str(error.value).startswith("situations_bg.json: ")


def test_bad_json_and_missing_file(tmp_path):
    bad = tmp_path / "situations_bg.json"
    bad.write_text("{ not json", encoding="utf-8")
    with pytest.raises(GuideDataError, match="not valid JSON"):
        load_guide(bad)
    with pytest.raises(GuideDataError, match="file not found"):
        load_guide(tmp_path / "missing.json")


# ------------------------------------------------------------------ the rules


@pytest.mark.parametrize(
    ("incident_type", "text", "situations", "flags"),
    [
        ("medical", "Мъж падна на улицата и не диша!", ["not_breathing", "fall_injury"], ["not_breathing"]),
        ("medical", "Жена припадна в магазина, не реагира", ["unconscious"], ["unconscious"]),
        ("fire", "Мирише на газ в апартамента", ["gas_smell", "building_fire"], []),
        ("other", "мирише на газ в мазето", ["gas_smell"], []),
        ("fire", "Гори апартамент на 5 етаж, има хора вътре", ["building_fire"], ["people_inside"]),
        ("fire", "Колата на паркинга гори", ["car_fire"], []),
        ("accident", "Катастрофа, има затиснат шофьор", ["road_accident", "people_trapped"], ["trapped"]),
        ("violence", "Двама бият човек, единият е с нож, още е тук", ["violence_now", "attacker_nearby"],
         ["attacker_present", "weapon"]),
        ("suspicious", "Изоставена раница на спирката", ["suspicious_object"], []),
        ("medical", "Детето получи гърч, има пяна на устата", ["seizure"], []),
        ("medical", "Силна болка в гърдите", ["chest_pain"], []),
        ("medical", "Бабата не се чувства добре", ["medical_general"], []),  # nothing matches: fallback
        ("accident", "", ["accident_general"], []),
        ("violence", "xyz", ["violence_general"], []),
    ],
)
def test_rules_on_bulgarian_texts(incident_type, text, situations, flags):
    result = analyse_rules(incident_type, text)
    assert list(result.situations) == situations
    assert list(result.flags) == flags
    assert result.source == "rules"
    assert result.steps[-1] == "Следвайте указанията на 112."


def test_stems_match_only_at_the_start_of_a_word():
    # "дим" is in "видимо", but not at the start of a word.
    assert analyse_rules("fire", "Видимо нищо").situations == ("fire_general",)
    assert analyse_rules("fire", "Видях ДИМ!").situations == ("building_smoke",)


def test_facts_from_the_text_close_their_questions():
    result = analyse_rules("medical", "Не диша")
    assert result.facts == {"breathing": "no"}
    assert "breathing" not in result.open_questions
    assert "conscious" in result.open_questions


def test_the_citizens_answer_wins_and_raises_flags():
    result = analyse_rules("medical", "Не диша", answers={"breathing": "yes", "conscious": "no"})
    assert result.facts["breathing"] == "yes"
    assert "not_breathing" not in result.flags
    assert "unconscious" in result.flags
    assert result.open_questions == ()


def test_an_answer_to_any_question_can_raise_its_flag():
    # The weapon question does not belong to the fallback, but the citizen answered it.
    result = analyse_rules("other", "", answers={"weapon": "yes"})
    assert "weapon" in result.flags


def test_steps_are_limited_and_unique():
    result = analyse_rules("medical", "не диша, припадна, кърви, гърч, болка в гърдите")
    assert len(result.steps) == guide.guide().max_steps + 1  # plus "Следвайте указанията на 112."
    assert len(set(result.steps)) == len(result.steps)


def test_no_doses_in_the_steps():
    for s in guide.guide().situations:
        for step in s.steps:
            assert " mg" not in step and "мг" not in step and "таблетк" not in step.lower(), step


# ------------------------------------------------------------------ merge


def model_result(situations=(), facts=None) -> GuideResult:
    return GuideResult("model", tuple(situations), facts or {}, (), (), ())


def test_merge_without_a_model_is_the_rules_result():
    rules = analyse_rules("medical", "не диша")
    assert merge("medical", rules, None) is rules


def test_merge_keeps_only_known_keys_of_the_type_and_the_model_wins_the_situation():
    rules = analyse_rules("medical", "не диша")
    model = model_result(
        ["chest_pain", "made_up_situation", "car_fire"],  # car_fire is not a medical situation
        {"conscious": "no", "made_up_question": "yes", "breathing_hard": "maybe", "breathing": "yes"},
    )
    merged = merge("medical", rules, model)
    assert merged.situations == ("chest_pain",)  # the model's valid situation wins
    assert merged.facts == {"breathing": "no", "conscious": "no"}  # the rules' breathing fact wins
    assert merged.flags == ("not_breathing", "unconscious")  # flags from both
    assert merged.source == "rules+model"
    assert all(step in {st for s in guide.guide().situations for st in s.steps} | set(guide.guide().always_steps)
               for step in merged.steps)


def test_merge_replaces_the_fallback_when_the_model_finds_a_situation():
    rules = analyse_rules("medical", "бабата не е добре")
    assert rules.situations == ("medical_general",)
    assert merge("medical", rules, model_result(["chest_pain"])).situations == ("chest_pain",)


def test_merge_keeps_the_rules_when_the_model_gives_only_the_fallback_or_nothing_valid():
    rules = analyse_rules("medical", "не диша")
    assert merge("medical", rules, model_result(["medical_general"])).situations == ("not_breathing",)
    assert merge("medical", rules, model_result(["car_fire", "flood"])).situations == ("not_breathing",)


def test_merge_puts_the_models_missing_questions_first_and_uses_its_summary():
    rules = analyse_rules("medical", "не диша")
    model = GuideResult("model", (), {}, (), (), ("weapon", "breathing", "made_up"), "Мъж не диша на спирката.")
    merged = merge("medical", rules, model)
    assert merged.open_questions[0] == "weapon"
    assert "breathing" not in merged.open_questions and "made_up" not in merged.open_questions
    assert merged.summary == "Мъж не диша на спирката."


# ------------------------------------------------------------------ the API


def report(client, text, type_="medical", user="citizen1"):
    response = send_report(client, login(client, user), type_, description=text)
    assert response.status_code == 201
    return response.json()


def ask(client, incident_id, key, **extra):
    return client.post(
        f"/api/incidents/{incident_id}/guide/questions",
        json={"key": key, **extra},
        headers=auth(login(client, "operator")),
    )


def guide_of(client, incident_id):
    return client.get(f"/api/incidents/{incident_id}/guide", headers=auth(login(client, "operator"))).json()


def events(incident_id):
    with SessionLocal() as db:
        return [e.text for e in db.get(Incident, incident_id).events]


def test_a_new_report_gets_the_steps_at_once_and_the_analysis_is_stored(client):
    body = report(client, "Мъж припадна и не диша")
    assert body["guide"]["situations"] == ["Човек не диша", "Човек в безсъзнание"]
    assert body["guide"]["steps"][0] == "Не оставяйте човека сам."
    assert body["guide"]["steps"][-1] == "Следвайте указанията на 112."

    with SessionLocal() as db:
        [row] = db.scalars(select(GuideAnalysis)).all()
    assert row.source == "rules" and row.incident_id == body["incident_id"]
    assert json.loads(row.situations) == ["not_breathing", "unconscious"]
    assert json.loads(row.facts) == {"breathing": "no", "conscious": "no"}


def test_operator_sees_the_guide(client):
    incident_id = report(client, "Жена припадна")["incident_id"]
    view = guide_of(client, incident_id)
    assert [s["key"] for s in view["situations"]] == ["unconscious"]
    assert view["flags"] == [{"key": "unconscious", "label": "Възможно в безсъзнание"}]
    questions = {q["key"]: q for q in view["questions"]}
    assert questions["conscious"]["status"] == "known"
    assert questions["breathing"]["status"] == "not_asked"
    assert [o["label"] for o in questions["breathing"]["options"]] == ["да", "не", "не знам"]


def test_question_flow(client):
    incident_id = report(client, "Жена припадна")["incident_id"]
    with connect(client, "citizen1") as citizen, connect(client, "operator") as operator:
        response = ask(client, incident_id, "breathing")
        assert response.status_code == 201
        sent = [m["data"] for m in events_until_pong(citizen) if m["event"] == "guide_question"]
        assert [q["question"] for q in sent] == ["Човекът диша ли?"]
        assert any(m["event"] == "guide_updated" for m in events_until_pong(operator))
    assert "Въпрос към подателя: Човекът диша ли?" in events(incident_id)

    token = login(client, "citizen1")
    [open_question] = client.get("/api/guide/questions", headers=auth(token)).json()
    assert open_question["key"] == "breathing"
    assert guide_of(client, incident_id)["questions"][0]["status"] == "asked"

    answer = client.post(
        f"/api/guide/questions/{open_question['id']}",
        json={"answer": "no", "text": "  лежи по гръб  "},
        headers=auth(token),
    )
    assert answer.status_code == 200
    assert "Отговор: Човекът диша ли? – не: лежи по гръб" in events(incident_id)
    assert client.get("/api/guide/questions", headers=auth(token)).json() == []

    view = guide_of(client, incident_id)
    assert {"key": "not_breathing", "label": "Възможно не диша"} in view["flags"]
    breathing = next(q for q in view["questions"] if q["key"] == "breathing")
    assert breathing["status"] == "answered"
    assert breathing["asked"]["answer_label"] == "не" and breathing["asked"]["answer_text"] == "лежи по гръб"
    with SessionLocal() as db:
        assert len(db.scalars(select(GuideAnalysis)).all()) == 2  # analysed again after the answer


def test_only_one_open_question_per_key(client):
    incident_id = report(client, "Жена припадна")["incident_id"]
    assert ask(client, incident_id, "breathing").status_code == 201
    second = ask(client, incident_id, "breathing")
    assert second.status_code == 409
    assert ask(client, incident_id, "head_injury").status_code == 201


def test_operator_cannot_ask_a_key_that_is_not_in_the_list(client):
    incident_id = report(client, "Жена припадна")["incident_id"]
    response = ask(client, incident_id, "what_is_your_address")
    assert response.status_code == 422
    with SessionLocal() as db:
        assert db.scalars(select(GuideQuestion)).all() == []


def test_citizen_cannot_answer_someone_elses_question(client):
    incident_id = report(client, "Жена припадна")["incident_id"]
    question_id = ask(client, incident_id, "breathing").json()["questions"][0]["asked"]["id"]

    other = login(client, "citizen2")
    assert client.get("/api/guide/questions", headers=auth(other)).json() == []
    response = client.post(f"/api/guide/questions/{question_id}", json={"answer": "yes"}, headers=auth(other))
    assert response.status_code == 404
    with SessionLocal() as db:
        assert db.get(GuideQuestion, question_id).answer is None


def test_only_the_allowed_options_and_only_once(client):
    incident_id = report(client, "Жена припадна")["incident_id"]
    question_id = ask(client, incident_id, "breathing").json()["questions"][0]["asked"]["id"]
    token = login(client, "citizen1")
    url = f"/api/guide/questions/{question_id}"

    assert client.post(url, json={"answer": "maybe"}, headers=auth(token)).status_code == 422
    assert client.post(url, json={"answer": "yes", "text": "x" * 201}, headers=auth(token)).status_code == 422
    assert client.post(url, json={"answer": "yes"}, headers=auth(token)).status_code == 200
    assert client.post(url, json={"answer": "no"}, headers=auth(token)).status_code == 409


def test_roles(client):
    incident_id = report(client, "Жена припадна")["incident_id"]
    citizen = auth(login(client, "citizen1"))
    assert client.get(f"/api/incidents/{incident_id}/guide", headers=citizen).status_code == 403
    assert client.post(f"/api/incidents/{incident_id}/guide/questions", json={"key": "breathing"},
                       headers=citizen).status_code == 403
    operator = auth(login(client, "operator"))
    assert client.get("/api/guide/questions", headers=operator).status_code == 403


def test_closed_incident_gets_no_new_questions(client):
    incident_id = report(client, "Жена припадна")["incident_id"]
    operator = auth(login(client, "operator"))
    assert client.post(f"/api/incidents/{incident_id}/resolve", json={}, headers=operator).status_code == 200
    assert ask(client, incident_id, "breathing").status_code == 409


def test_push_is_used_when_the_citizen_is_not_connected(client, monkeypatch):
    from app import notify

    sent = []
    monkeypatch.setattr(notify.push, "push_enabled", lambda: True)
    monkeypatch.setattr(notify.push, "queue", lambda user_id, payload: sent.append((user_id, payload)))
    incident_id = report(client, "Жена припадна")["incident_id"]
    assert ask(client, incident_id, "breathing").status_code == 201
    [(user_id, payload)] = sent
    assert payload["body"] == "Човекът диша ли?" and payload["tag"].startswith("guide-")


def test_question_goes_to_the_chosen_report(client):
    first = report(client, "Жена припадна")
    second = report(client, "Жена лежи на земята", user="citizen2")
    assert first["incident_id"] == second["incident_id"]
    response = ask(client, first["incident_id"], "breathing", report_id=first["report_id"])
    assert response.status_code == 201
    assert len(client.get("/api/guide/questions", headers=auth(login(client, "citizen1"))).json()) == 1
    assert client.get("/api/guide/questions", headers=auth(login(client, "citizen2"))).json() == []
