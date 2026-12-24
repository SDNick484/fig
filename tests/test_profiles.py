"""Profiles: GET, POST, PATCH and DELETE /api/profiles."""

import logging
from collections.abc import Iterator
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from fig.app import create_app
from fig.config import Settings
from fig.db import Database
from fig.errors import ApiError
from fig.profiles import create_profile
from tests.factories import make_profile
from tests.security.conftest import (  # noqa: F401 (fixtures)
    AUDIENCE,
    TEAM,
    MakeToken,
    certs,
    make_token,
    signing_key,
)
from tests.security.test_middleware import network, tunnel  # noqa: F401 (fixtures)

PROFILE_KEYS = {"id", "name", "color", "settings"}


@pytest.fixture
def access(settings: Settings) -> Iterator[TestClient]:
    """A server with Access settings, so that tunnel requests can be checked."""
    app = create_app(
        replace(settings, access_team_domain=TEAM, access_audience=AUDIENCE, web_dir=None)
    )
    with TestClient(app, headers={"X-Requested-With": "XMLHttpRequest"}) as client:
        yield client


def add(client: TestClient, name: str = "Sam", color: str = "#4F9A94") -> dict[str, object]:
    response = client.post("/api/profiles", json={"name": name, "color": color})
    assert response.status_code == 201, response.text
    return response.json()


def error_code(response: object) -> str:
    return response.json()["error"]["code"]  # type: ignore[attr-defined,no-any-return]


# Listing and creating


def test_the_list_starts_empty_with_no_suggestion(client: TestClient) -> None:
    assert client.get("/api/profiles").json() == {"profiles": [], "suggestedId": None}


def test_create_answers_201_with_a_profile_and_no_email(client: TestClient) -> None:
    profile = add(client, name="Sam", color="#4F9A94")
    assert set(profile) == PROFILE_KEYS
    assert profile["name"] == "Sam"
    assert profile["color"] == "#4f9a94"  # stored in lower case
    assert profile["settings"] == {"moodbarStyle": "normal"}


def test_the_list_holds_profiles_in_creation_order(client: TestClient) -> None:
    first = add(client, name="Sam")
    second = add(client, name="Jordan", color="#123456")
    body = client.get("/api/profiles").json()
    assert [p["id"] for p in body["profiles"]] == [first["id"], second["id"]]


@pytest.mark.parametrize("name", ["", "   ", "x" * 41, "tab\there", "line\nbreak", "bell\x07"])
def test_a_bad_name_is_refused(client: TestClient, name: str) -> None:
    response = client.post("/api/profiles", json={"name": name, "color": "#123456"})
    assert response.status_code == 400
    assert error_code(response) == "bad_request"


def test_a_name_of_forty_characters_is_allowed_and_trimmed(client: TestClient) -> None:
    assert add(client, name="  " + "x" * 40 + "  ")["name"] == "x" * 40


@pytest.mark.parametrize(
    "color", ["123456", "#12345", "#1234567", "#12345g", "red", "#abc", " #123456"]
)
def test_a_bad_color_is_refused(client: TestClient, color: str) -> None:
    response = client.post("/api/profiles", json={"name": "Sam", "color": color})
    assert response.status_code == 400


def test_color_is_accepted_in_any_case(client: TestClient) -> None:
    assert add(client, name="Sam", color="#ABCDEF")["color"] == "#abcdef"


@pytest.mark.parametrize("other", ["sam", "SAM", "SaM"])
def test_a_name_that_differs_only_in_ascii_case_is_taken(client: TestClient, other: str) -> None:
    add(client, name="Sam")
    response = client.post("/api/profiles", json={"name": other, "color": "#123456"})
    assert response.status_code == 400


def test_a_name_taken_after_casefold_is_refused(client: TestClient) -> None:
    # The database folds ASCII only, so the check in Python must do the rest.
    add(client, name="STRASSE")
    response = client.post("/api/profiles", json={"name": "Straße", "color": "#123456"})
    assert response.status_code == 400


def test_a_name_taken_in_another_unicode_form_is_refused(client: TestClient) -> None:
    add(client, name="Caf\u00e9")  # precomposed é
    response = client.post("/api/profiles", json={"name": "Cafe\u0301", "color": "#123456"})
    assert response.status_code == 400


def test_the_stored_name_is_in_nfc(client: TestClient) -> None:
    assert add(client, name="Cafe\u0301")["name"] == "Caf\u00e9"


def test_a_request_without_name_or_color_is_refused(client: TestClient) -> None:
    assert client.post("/api/profiles", json={"name": "Sam"}).status_code == 400
    assert client.post("/api/profiles", json={"color": "#123456"}).status_code == 400
    assert client.post("/api/profiles", json=[]).status_code == 400


def test_an_unknown_field_is_refused(client: TestClient) -> None:
    response = client.post("/api/profiles", json={"name": "Sam", "color": "#123456", "x": 1})
    assert response.status_code == 400


def test_profiles_need_no_profile_header(client: TestClient) -> None:
    add(client)
    assert client.get("/api/profiles", headers={"X-Fig-Profile": "999"}).status_code == 200


# PATCH


def test_patch_changes_only_the_given_fields(client: TestClient) -> None:
    profile = add(client, name="Sam", color="#123456")
    response = client.patch(f"/api/profiles/{profile['id']}", json={"color": "#ABCDEF"})
    assert response.status_code == 200
    assert response.json() == {**profile, "color": "#abcdef"}


def test_patch_renames_and_keeps_the_own_name_allowed(client: TestClient) -> None:
    profile = add(client, name="Sam")
    url = f"/api/profiles/{profile['id']}"
    assert client.patch(url, json={"name": "sam"}).json()["name"] == "sam"
    assert client.patch(url, json={"name": " Sam "}).json()["name"] == "Sam"


def test_patch_to_another_profiles_name_is_refused(client: TestClient) -> None:
    add(client, name="Jordan")
    sam = add(client, name="Sam")
    response = client.patch(f"/api/profiles/{sam['id']}", json={"name": "JORDAN"})
    assert response.status_code == 400


def test_patch_cannot_clear_the_name_or_the_color(client: TestClient) -> None:
    profile = add(client)
    url = f"/api/profiles/{profile['id']}"
    assert client.patch(url, json={"name": None}).status_code == 400
    assert client.patch(url, json={"color": ""}).status_code == 400


def test_settings_are_merged_with_the_stored_ones(client: TestClient) -> None:
    profile = add(client)
    url = f"/api/profiles/{profile['id']}"
    client.patch(url, json={"settings": {"moodbarStyle": "frozen"}})
    response = client.patch(url, json={"name": "Jordan"})
    assert response.json()["settings"] == {"moodbarStyle": "frozen"}


@pytest.mark.parametrize(
    "value",
    [
        {"unknownKey": "x"},
        {"moodbarStyle": "rainbow"},
        {"moodbarStyle": None},
        {"moodbar_style": "angry"},
        "normal",
    ],
)
def test_a_bad_setting_is_refused(client: TestClient, value: object) -> None:
    profile = add(client)
    response = client.patch(f"/api/profiles/{profile['id']}", json={"settings": value})
    assert response.status_code == 400
    assert client.get("/api/profiles").json()["profiles"][0]["settings"] == {
        "moodbarStyle": "normal"
    }


def test_stored_settings_are_read_tolerantly(db: Database, client: TestClient) -> None:
    profile = add(client)
    with db.write() as conn:
        conn.execute(
            "UPDATE profiles SET settings = ? WHERE id = ?",
            ('{"retiredKey": 1, "moodbarStyle": "bogus"}', profile["id"]),
        )
    settings = client.get("/api/profiles").json()["profiles"][0]["settings"]
    assert settings == {"moodbarStyle": "normal"}


def test_patch_an_unknown_profile_is_404(client: TestClient) -> None:
    response = client.patch("/api/profiles/999", json={"name": "Sam"})
    assert response.status_code == 404
    assert error_code(response) == "not_found"


def test_an_id_that_cannot_be_a_row_is_404_or_400(client: TestClient) -> None:
    assert client.patch("/api/profiles/99999999999999999999", json={}).status_code in (400, 404)
    assert client.patch("/api/profiles/abc", json={}).status_code == 400


# Email


def test_email_is_stored_trimmed_and_lower_case_and_never_returned(client: TestClient) -> None:
    profile = add(client)
    response = client.patch(f"/api/profiles/{profile['id']}", json={"email": "  Alex@Example.COM "})
    assert response.status_code == 200
    assert "email" not in response.json()
    assert "alex@example.com" not in client.get("/api/profiles").text.lower()
    assert "alex@example.com" not in response.text.lower()


@pytest.mark.parametrize("value", [None, ""])
def test_null_or_empty_email_clears_it(db: Database, client: TestClient, value: object) -> None:
    profile = add(client)
    url = f"/api/profiles/{profile['id']}"
    client.patch(url, json={"email": "alex@example.com"})
    assert client.patch(url, json={"email": value}).status_code == 200
    with db.read() as conn:
        row = conn.execute("SELECT email FROM profiles WHERE id = ?", (profile["id"],)).fetchone()
    assert row["email"] is None


@pytest.mark.parametrize("value", ["not an address", "a@b@c.d", "x" * 250 + "@example.com", 7])
def test_a_bad_email_is_refused(client: TestClient, value: object) -> None:
    profile = add(client)
    response = client.patch(f"/api/profiles/{profile['id']}", json={"email": value})
    assert response.status_code == 400


def test_an_email_used_by_another_profile_is_refused_without_naming_it(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    other = add(client, name="Jordan")
    client.patch(f"/api/profiles/{other['id']}", json={"email": "alex@example.com"})
    sam = add(client, name="Sam")
    with caplog.at_level(logging.DEBUG):
        response = client.patch(f"/api/profiles/{sam['id']}", json={"email": "ALEX@example.com"})
    assert response.status_code == 400
    assert "Jordan" not in response.text and "alex" not in response.text.lower()
    assert "alex" not in caplog.text.lower()


def test_an_email_change_from_a_tunnel_is_refused(
    db: Database,
    access: TestClient,
    make_token: MakeToken,  # noqa: F811
) -> None:
    profile = make_profile_row(db)
    response = access.patch(
        f"/api/profiles/{profile}", json={"email": "sam@example.com"}, headers=tunnel(make_token())
    )
    assert response.status_code == 403
    with db.read() as conn:
        row = conn.execute("SELECT email FROM profiles WHERE id = ?", (profile,)).fetchone()
    assert row["email"] is None


def test_a_tunnel_patch_without_email_is_allowed(
    db: Database,
    access: TestClient,
    make_token: MakeToken,  # noqa: F811
) -> None:
    profile = make_profile_row(db)
    response = access.patch(
        f"/api/profiles/{profile}", json={"color": "#101010"}, headers=tunnel(make_token())
    )
    assert response.status_code == 200


def make_profile_row(db: Database) -> int:
    with db.write() as conn:
        return make_profile(conn, name="Sam")


# The suggestion


def test_the_suggestion_matches_the_access_email_in_any_case(
    client: TestClient,
    access: TestClient,
    make_token: MakeToken,  # noqa: F811
    db: Database,
) -> None:
    sam = add(client, name="Sam")
    other = add(client, name="Jordan")
    client.patch(f"/api/profiles/{sam['id']}", json={"email": "alex@example.com"})
    client.patch(f"/api/profiles/{other['id']}", json={"email": "sam@example.com"})
    # The database is shared by both clients.
    token = make_token(email="Alex@Example.COM")
    body = access.get("/api/profiles", headers=tunnel(token)).json()
    assert body["suggestedId"] == sam["id"]
    assert "example.com" not in access.get("/api/profiles", headers=tunnel(token)).text


def test_no_suggestion_when_no_profile_has_the_email(
    client: TestClient,
    access: TestClient,
    make_token: MakeToken,  # noqa: F811
) -> None:
    add(client, name="Sam")
    body = access.get("/api/profiles", headers=tunnel(make_token(email="x@example.com"))).json()
    assert body["suggestedId"] is None


def test_no_suggestion_for_a_local_request(client: TestClient) -> None:
    profile = add(client, name="Sam")
    client.patch(f"/api/profiles/{profile['id']}", json={"email": "alex@example.com"})
    assert client.get("/api/profiles").json()["suggestedId"] is None


# DELETE


def test_delete_needs_the_name_as_confirm_and_deletes_nothing_otherwise(
    db: Database, client: TestClient
) -> None:
    profile = add(client, name="Sam")
    url = f"/api/profiles/{profile['id']}"
    assert client.delete(url).status_code == 400
    assert client.delete(f"{url}?confirm=sam ").status_code == 400
    assert client.delete(f"{url}?confirm=Jordan").status_code == 400
    assert len(client.get("/api/profiles").json()["profiles"]) == 1


def test_delete_with_the_name_answers_204(client: TestClient) -> None:
    profile = add(client, name="Sam")
    response = client.delete(f"/api/profiles/{profile['id']}?confirm=Sam")
    assert response.status_code == 204
    assert response.content == b""
    assert client.get("/api/profiles").json()["profiles"] == []


def test_delete_an_unknown_profile_is_404(client: TestClient) -> None:
    response = client.delete("/api/profiles/999?confirm=Sam")
    assert response.status_code == 404


def test_delete_removes_rows_that_refer_to_the_profile(db: Database, client: TestClient) -> None:
    # Later tables (stats, plays, playlists) hang off profiles the same way.
    with db.write() as conn:
        conn.execute(
            "CREATE TABLE probe_rows (id INTEGER PRIMARY KEY,"
            " profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE)"
        )
    profile = add(client, name="Sam")
    keeper = add(client, name="Jordan")
    with db.write() as conn:
        conn.executemany(
            "INSERT INTO probe_rows (profile_id) VALUES (?)",
            [(profile["id"],), (profile["id"],), (keeper["id"],)],
        )
    assert client.delete(f"/api/profiles/{profile['id']}?confirm=Sam").status_code == 204
    with db.read() as conn:
        rows = [r["profile_id"] for r in conn.execute("SELECT profile_id FROM probe_rows")]
    assert rows == [keeper["id"]]


def test_a_deleted_id_is_not_reused(client: TestClient) -> None:
    first = add(client, name="Sam")
    client.delete(f"/api/profiles/{first['id']}?confirm=Sam")
    assert add(client, name="Sam")["id"] != first["id"]


# Shared creation function


def test_create_profile_takes_a_connection_and_is_the_one_creation_path(db: Database) -> None:
    with db.write() as conn:
        new_id = create_profile(conn, name=" Sam ", color="#ABCDEF")
    with db.read() as conn:
        row = conn.execute("SELECT name, color FROM profiles WHERE id = ?", (new_id,)).fetchone()
    assert (row["name"], row["color"]) == ("Sam", "#abcdef")


def test_a_failed_creation_inside_a_transaction_leaves_nothing(db: Database) -> None:
    with pytest.raises(ApiError), db.write() as conn:
        create_profile(conn, name="Sam", color="#123456")
        create_profile(conn, name="sam", color="#123456")  # taken: the transaction is undone
    with db.read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM profiles").fetchone()[0] == 0
