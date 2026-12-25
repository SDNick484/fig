"""scripts/check_shared.sh, with stand-ins for the network."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "scripts" / "check_shared.sh"
GIT = shutil.which("git") or "git"


def git(folder: Path, *arguments: str) -> str:
    who = ["-c", "user.name=Alex", "-c", "user.email=alex@example.com"]
    done = subprocess.run(
        [GIT, *who, *arguments], cwd=folder, check=True, capture_output=True, text=True
    )
    return done.stdout.strip()


def executable(path: Path, text: str) -> Path:
    path.write_text(f"#!/bin/sh\n{text}\n")
    path.chmod(0o755)
    return path


class Place:
    """A folder like mcp/, whose shared files come from a repository on this machine."""

    def __init__(self, tmp_path: Path) -> None:
        self.shared = tmp_path / "shared"
        self.mcp = tmp_path / "mcp"
        self.bin = tmp_path / "bin"
        for folder in (self.shared, self.mcp, self.bin):
            folder.mkdir()
        (self.shared / "logsafe.py").write_text("shared\n")
        git(self.shared, "init", "-q")
        git(self.shared, "add", ".")
        git(self.shared, "commit", "-q", "-m", "first")
        self.commit = git(self.shared, "rev-parse", "HEAD")
        (self.mcp / "logsafe.py").write_text("shared\n")
        self.lock(self.commit)
        # In place of github.com, and without waiting.
        self.git_from(self.shared)
        executable(self.bin / "sleep", 'echo "slept $1"')

    def lock(self, commit: str) -> None:
        text = f'repo = "example/shared"\ncommit = "{commit}"\npackage = "fig_mcp"\n'
        (self.mcp / "shared.lock").write_text(text)

    def git_from(self, source: Path) -> None:
        url = "https://github.com/example/shared.git"
        executable(self.bin / "git", f'exec {GIT} -c "url.{source}.insteadOf={url}" "$@"')

    def check(self, online: int) -> subprocess.CompletedProcess[str]:
        """`online` is what sync_shared.py exits with when it asks the file server."""
        python = executable(
            self.bin / "python",
            # python scripts/sync_shared.py --check [--source DIR]
            f'[ "$3" = --source ] || {{ echo "asked online"; exit {online}; }}\n'
            'echo "compared with a copy"; cmp -s logsafe.py "$4/logsafe.py"',
        )
        path = f"{self.bin}{os.pathsep}{os.environ['PATH']}"
        return subprocess.run(
            [str(SCRIPT), str(python)],
            cwd=self.mcp,
            env={**os.environ, "PATH": path},
            capture_output=True,
            text=True,
        )


@pytest.fixture
def place(tmp_path: Path) -> Place:
    return Place(tmp_path)


@pytest.mark.parametrize("status", [0, 1])
def test_an_answer_from_the_file_server_is_final(place: Place, status: int) -> None:
    done = place.check(online=status)
    assert done.returncode == status
    assert done.stdout.splitlines() == ["asked online"]


def test_a_busy_file_server_is_replaced_by_git(place: Place) -> None:
    done = place.check(online=2)
    assert done.returncode == 0, done.stderr
    assert "compared with a copy" in done.stdout
    assert "slept" not in done.stdout


def test_a_file_that_differs_from_the_copy_still_fails(place: Place) -> None:
    (place.mcp / "logsafe.py").write_text("changed\n")
    assert place.check(online=2).returncode == 1


def test_the_copy_is_the_pinned_commit_and_not_a_newer_one(place: Place) -> None:
    (place.shared / "logsafe.py").write_text("newer\n")
    git(place.shared, "commit", "-q", "-a", "-m", "second")
    assert place.check(online=2).returncode == 0


def test_no_answer_from_either_is_not_a_pass(place: Place, tmp_path: Path) -> None:
    place.git_from(tmp_path / "gone")
    done = place.check(online=2)
    assert done.returncode == 2
    assert [line for line in done.stdout.splitlines() if line.startswith("slept")] == [
        "slept 5",
        "slept 15",
        "slept 30",
    ]
    assert "compared with a copy" not in done.stdout
