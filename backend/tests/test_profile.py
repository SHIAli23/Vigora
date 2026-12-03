"""Tests for the profile, the settings and the password change."""

import pytest

from tests.conftest import NEAR, POINT, auth, login, send_report, share_location
from tests.test_witness import connect, witness_questions


def get_profile(client, token):
    response = client.get("/api/me/profile", headers=auth(token))
    assert response.status_code == 200, response.text
    return response.json()


def change_password(client, token, current, new):
    return client.post(
        "/api/me/password",
        json={"current_password": current, "new_password": new},
        headers=auth(token),
    )


# ---------- Profile ----------


def test_profile_needs_login(client):
    assert client.get("/api/me/profile").status_code == 401


@pytest.mark.parametrize("username, role", [("citizen1", "citizen"), ("operator", "operator"), ("med1", "team")])
def test_profile_for_each_role_has_no_trust(client, username, role):
    response = client.get("/api/me/profile", headers=auth(login(client, username)))
    assert response.status_code == 200
    assert "trust" not in response.text
    profile = response.json()
    assert profile["username"] == username
    assert profile["role"] == role
    assert profile["full_name"]
    assert profile["created_at"]
    assert profile["settings"] == {"witness_questions": True, "language": "bg"}


def test_team_member_profile_has_team_name_and_type(client):
    profile = get_profile(client, login(client, "fire1"))
    assert profile["team_name"].startswith("Пожарна 1")
    assert profile["team_kind"] == "fire"
    assert profile["team_kind_label"] == "Пожарен екип"
    assert profile["activity"] is None


def test_operator_profile_has_no_team_and_no_activity(client):
    profile = get_profile(client, login(client, "operator"))
    assert profile["team_name"] is None
    assert profile["team_kind"] is None
    assert profile["activity"] is None


def test_new_citizen_has_empty_activity(client):
    activity = get_profile(client, login(client, "citizen1"))["activity"]
    assert activity == {
        "reports_sent": 0,
        "reports_confirmed": 0,
        "witness_answers": 0,
        "last_report": None,
    }


def test_citizen_activity_counts_reports_confirmations_and_answers(client):
    reporter = login(client, "citizen1")
    with connect(client, "citizen2") as witness:
        share_location(witness, *NEAR)
        assert send_report(client, reporter, "medical", POINT).status_code == 201
        question = witness_questions(witness)[0]

    witness_token = login(client, "citizen2")
    answer = client.post(
        f"/api/witness/{question['request_id']}", data={"answer": "yes"}, headers=auth(witness_token)
    )
    assert answer.status_code == 200, answer.text

    activity = get_profile(client, reporter)["activity"]
    assert activity["reports_sent"] == 1
    assert activity["reports_confirmed"] == 1
    assert activity["witness_answers"] == 0
    assert activity["last_report"]["type"] == "medical"
    assert activity["last_report"]["type_label"]
    assert activity["last_report"]["status"] == "new"
    assert activity["last_report"]["status_label"]
    assert activity["last_report"]["created_at"]

    assert get_profile(client, witness_token)["activity"]["witness_answers"] == 1


# ---------- Settings ----------


def test_settings_are_saved(client):
    token = login(client, "citizen1")
    response = client.patch(
        "/api/me/settings", json={"witness_questions": False, "language": "en"}, headers=auth(token)
    )
    assert response.status_code == 200
    assert response.json() == {"witness_questions": False, "language": "en"}
    assert get_profile(client, token)["settings"] == {"witness_questions": False, "language": "en"}


def test_settings_change_only_the_given_field(client):
    token = login(client, "citizen1")
    client.patch("/api/me/settings", json={"witness_questions": False}, headers=auth(token))
    response = client.patch("/api/me/settings", json={"language": "en"}, headers=auth(token))
    assert response.json() == {"witness_questions": False, "language": "en"}


@pytest.mark.parametrize(
    "body",
    [{"language": "de"}, {"language": ""}, {"witness_questions": "maybe"}, {"witness_questions": None, "language": 5}],
)
def test_invalid_settings_are_refused(client, body):
    token = login(client, "citizen1")
    response = client.patch("/api/me/settings", json=body, headers=auth(token))
    assert response.status_code == 422
    assert get_profile(client, token)["settings"] == {"witness_questions": True, "language": "bg"}


def test_settings_need_login(client):
    assert client.patch("/api/me/settings", json={"language": "en"}).status_code == 401


# ---------- Password ----------


def test_wrong_current_password_is_refused(client):
    token = login(client, "citizen1")
    response = change_password(client, token, "wrong-password", "a-new-password")
    assert response.status_code == 400
    assert response.json()["detail"] == "Текущата парола е грешна"


def test_too_short_new_password_is_refused(client):
    token = login(client, "citizen1")
    response = change_password(client, token, "citizen123", "short")
    assert response.status_code == 400
    assert "8 знака" in response.json()["detail"]


def test_new_password_must_differ(client):
    token = login(client, "operator")
    response = change_password(client, token, "operator123", "operator123")
    assert response.status_code == 400


def test_password_change_works_and_new_password_logs_in(client):
    token = login(client, "citizen1")
    response = change_password(client, token, "citizen123", "a-new-password")
    assert response.status_code == 200

    old = client.post("/api/auth/login", json={"username": "citizen1", "password": "citizen123"})
    assert old.status_code == 401
    new = client.post("/api/auth/login", json={"username": "citizen1", "password": "a-new-password"})
    assert new.status_code == 200


def test_password_change_is_rate_limited(client):
    from app.config import settings

    token = login(client, "citizen1")
    for _ in range(settings.password_limit_count):
        assert change_password(client, token, "wrong-password", "a-new-password").status_code == 400
    response = change_password(client, token, "citizen123", "a-new-password")
    assert response.status_code == 429


# ---------- Witness questions off ----------


def test_citizen_with_witness_questions_off_is_not_asked(client):
    witness_token = login(client, "citizen2")
    client.patch("/api/me/settings", json={"witness_questions": False}, headers=auth(witness_token))

    reporter = login(client, "citizen1")
    with connect(client, "citizen2") as witness:
        share_location(witness, *NEAR)
        response = send_report(client, reporter, "medical", POINT)
        assert response.json()["witnesses_asked"] == 0
        assert witness_questions(witness) == []


def test_other_citizens_are_still_asked_when_one_turned_it_off(client):
    client.patch("/api/me/settings", json={"witness_questions": False}, headers=auth(login(client, "citizen2")))

    reporter = login(client, "citizen1")
    with connect(client, "citizen2") as off, connect(client, "citizen3") as on:
        share_location(off, *NEAR)
        share_location(on, *NEAR)
        response = send_report(client, reporter, "medical", POINT)
        assert response.json()["witnesses_asked"] == 1
        assert witness_questions(off) == []
        assert len(witness_questions(on)) == 1
