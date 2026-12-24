"""The commit in GET /api/health, which ha-deploy reads after a deploy. See docs/ha-deploy.md."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from fig.app import create_app
from fig.config import Settings

SHA = "0123456789abcdef0123456789abcdef01234567"


@pytest.fixture
def release(settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "release"
    folder.mkdir()
    monkeypatch.chdir(folder)
    return folder


def test_reports_the_commit_of_the_release_it_runs_in(settings: Settings, release: Path) -> None:
    (release / "COMMIT").write_text(f"{SHA}\nexample/fig\n")
    client = TestClient(create_app(settings))
    answer = client.get("/api/health")
    assert answer.status_code == 200
    assert answer.json()["commit"] == SHA
    assert answer.headers["cache-control"] == "no-store"
    # It is read for every request.
    (release / "COMMIT").write_text("f" * 40 + "\n")
    assert client.get("/api/health").json()["commit"] == "f" * 40


def test_stays_with_its_release_when_the_folder_changes(
    settings: Settings, release: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (release / "COMMIT").write_text(f"{SHA}\n")
    client = TestClient(create_app(settings))
    monkeypatch.chdir("/")
    assert client.get("/api/health").json()["commit"] == SHA


@pytest.mark.parametrize("text", [None, "", "not a commit\n", "abc123\n"])
def test_has_no_commit_outside_a_release(
    settings: Settings, release: Path, text: str | None
) -> None:
    if text is not None:
        (release / "COMMIT").write_text(text)
    answer = TestClient(create_app(settings)).get("/api/health")
    assert answer.status_code == 200
    assert "commit" not in answer.json()


def test_a_release_with_a_broken_database_is_not_reported_as_deployed(
    settings: Settings, release: Path
) -> None:
    (release / "COMMIT").write_text(f"{SHA}\n")
    client = TestClient(create_app(settings))
    for file in settings.data_dir.glob("fig.db*"):
        file.unlink()
    (settings.data_dir / "fig.db").write_bytes(b"not a database" * 100)
    answer = client.get("/api/health")
    assert answer.status_code == 503
    assert "commit" not in answer.json()
