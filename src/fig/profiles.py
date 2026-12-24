"""Profiles: what a name, a color, a setting, and an email may be, and how a profile is made.

Every write runs inside the caller's transaction, so a name or email is checked and
stored atomically. Email addresses are never put in an error message or a log line.
"""

import json
import re
import sqlite3
import time
import unicodedata
from collections.abc import Mapping

from fig.api.models import ProfileModel, ProfileSettingsModel
from fig.errors import ApiError
from fig.smart.defaults import ensure_defaults

NAME_LIMIT = 40
EMAIL_LIMIT = 254
_COLOR = re.compile(r"#[0-9a-fA-F]{6}")
_EMAIL = re.compile(r"[^@\s\x00-\x1f]+@[^@\s\x00-\x1f]+")

# The setting names and the values each accepts, and the value a missing one takes.
SETTING_CHOICES: dict[str, frozenset[str]] = {
    "moodbarStyle": frozenset({"normal", "angry", "frozen", "happy", "system"}),
}
DEFAULT_SETTINGS: dict[str, str] = {"moodbarStyle": "normal"}


def _bad(message: str) -> ApiError:
    return ApiError(400, "bad_request", message)


def name_key(name: str) -> str:
    """The form two names are compared in: NFC, casefolded, then NFC again."""
    return unicodedata.normalize("NFC", unicodedata.normalize("NFC", name).casefold())


def clean_name(raw: object) -> str:
    """Trimmed, in NFC, 1 to 40 characters, with no control characters."""
    if not isinstance(raw, str):
        raise _bad("name must be text")
    name = unicodedata.normalize("NFC", raw.strip())
    if not 1 <= len(name) <= NAME_LIMIT:
        raise _bad(f"name must be 1 to {NAME_LIMIT} characters")
    if any(unicodedata.category(char) == "Cc" for char in name):
        raise _bad("name cannot contain control characters")
    return name


def clean_color(raw: object) -> str:
    if not isinstance(raw, str) or _COLOR.fullmatch(raw) is None:
        raise _bad("color must be # and six hex digits, such as #4f9a94")
    return raw.lower()


def clean_email(raw: object) -> str | None:
    """Trimmed and in lower case. None (clears it) for null or an empty string."""
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise _bad("email must be text")
    email = raw.strip().lower()
    if email == "":
        return None
    if len(email) > EMAIL_LIMIT or _EMAIL.fullmatch(email) is None:
        raise _bad("email must look like an address")
    return email


def clean_settings_patch(raw: object) -> dict[str, str]:
    """The settings given, each checked. Anything unknown or wrong is refused."""
    if not isinstance(raw, dict):
        raise _bad("settings must be an object")
    patch: dict[str, str] = {}
    for key, value in raw.items():
        if key not in SETTING_CHOICES:
            raise _bad(f"unknown setting: {key}")
        if not isinstance(value, str) or value not in SETTING_CHOICES[key]:
            raise _bad(f"{key} has a value that is not allowed")
        patch[key] = value
    return patch


def read_settings(stored: str) -> dict[str, str]:
    """Stored settings, read tolerantly: unknown keys are ignored, and a missing or
    wrong value takes its default."""
    result = dict(DEFAULT_SETTINGS)
    try:
        values = json.loads(stored)
    except ValueError:
        return result
    if isinstance(values, dict):
        for key, choices in SETTING_CHOICES.items():
            if values.get(key) in choices:
                result[key] = values[key]
    return result


def _name_taken(conn: sqlite3.Connection, name: str, except_id: int | None) -> bool:
    key = name_key(name)
    rows = conn.execute("SELECT id, name FROM profiles").fetchall()
    return any(row["id"] != except_id and name_key(row["name"]) == key for row in rows)


def _email_taken(conn: sqlite3.Connection, email: str, except_id: int | None) -> bool:
    row = conn.execute(
        "SELECT 1 FROM profiles WHERE email = ? AND id IS NOT ?", (email, except_id)
    ).fetchone()
    return row is not None


def create_profile(
    conn: sqlite3.Connection, *, name: object, color: object, email: object = None
) -> int:
    """Add a profile inside the caller's transaction, and return its id.

    This is the one place a profile is made. It starts with the default smart playlists.
    """
    clean = clean_name(name)
    if _name_taken(conn, clean, None):
        raise _bad("a profile with that name already exists")
    address = clean_email(email)
    if address is not None and _email_taken(conn, address, None):
        raise _bad("that email is already used by another profile")
    cursor = conn.execute(
        "INSERT INTO profiles (name, color, email, settings, created_at) VALUES (?, ?, ?, ?, ?)",
        (clean, clean_color(color), address, "{}", int(time.time())),
    )
    if cursor.lastrowid is None:
        raise RuntimeError("SQLite did not report the new profile's id")
    ensure_defaults(conn, cursor.lastrowid)
    return cursor.lastrowid


def find_profile(conn: sqlite3.Connection, profile_id: int) -> sqlite3.Row:
    row = conn.execute(
        "SELECT id, name, color, email, settings FROM profiles WHERE id = ?", (profile_id,)
    ).fetchone()
    if row is None:
        raise ApiError(404, "not_found", "There is no such profile")
    return row  # type: ignore[no-any-return]


def update_profile(conn: sqlite3.Connection, profile_id: int, fields: Mapping[str, object]) -> None:
    """Change the given fields only. The caller has refused email from a tunnel."""
    row = find_profile(conn, profile_id)
    name = clean_name(fields["name"]) if "name" in fields else row["name"]
    if "name" in fields and _name_taken(conn, name, profile_id):
        raise _bad("a profile with that name already exists")
    color = clean_color(fields["color"]) if "color" in fields else row["color"]
    settings = dict(read_settings(row["settings"]))
    if "settings" in fields:
        settings.update(clean_settings_patch(fields["settings"]))
    email = row["email"]
    if "email" in fields:
        email = clean_email(fields["email"])
        if email is not None and _email_taken(conn, email, profile_id):
            raise _bad("that email is already used by another profile")
    conn.execute(
        "UPDATE profiles SET name = ?, color = ?, settings = ?, email = ? WHERE id = ?",
        (name, color, json.dumps(settings, sort_keys=True), email, profile_id),
    )


def delete_profile(conn: sqlite3.Connection, profile_id: int, confirm: str) -> None:
    """Delete a profile. Rows in other tables go with it (ON DELETE CASCADE)."""
    row = find_profile(conn, profile_id)
    if confirm != row["name"]:
        raise _bad("confirm must be the profile's name")
    conn.execute("DELETE FROM profiles WHERE id = ?", (profile_id,))


def suggested_id(conn: sqlite3.Connection, access_email: str | None) -> int | None:
    """The profile whose email is the Access login, in any case. Never the email itself."""
    if access_email is None:
        return None
    row = conn.execute(
        "SELECT id FROM profiles WHERE email = ?", (access_email.strip().lower(),)
    ).fetchone()
    return None if row is None else int(row["id"])


def profile_model(row: sqlite3.Row) -> ProfileModel:
    return ProfileModel(
        id=row["id"],
        name=row["name"],
        color=row["color"],
        settings=ProfileSettingsModel.model_validate(read_settings(row["settings"])),
    )
