import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "check_private.py"

# Made-up words. Addresses are assembled, so this file holds no private address.
WORDS = "Zanzibar\nquokka-host, fig.example.com"


def address(*parts: int) -> str:
    return ".".join(map(str, parts))


def run(root: Path, words: str | None = None) -> subprocess.CompletedProcess[str]:
    env = {"PATH": "/usr/bin:/bin"} | ({} if words is None else {"PRIVACY_DENYLIST": words})
    return subprocess.run(
        [sys.executable, str(SCRIPT), str(root)], capture_output=True, text=True, env=env
    )


def repository(tmp_path: Path, files: dict[str, bytes]) -> Path:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    for name, content in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True)
    return tmp_path


@pytest.mark.parametrize("word", ["Zanzibar", "ZANZIBAR", "zanzibar", "quokka-host"])
def test_finds_a_word_in_any_case(tmp_path: Path, word: str) -> None:
    root = repository(tmp_path, {"a/notes.txt": f"one\ntwo {word}.\n".encode()})
    result = run(root, WORDS)
    assert result.returncode == 1
    assert "a/notes.txt:2" in result.stdout
    assert word.lower() not in (result.stdout + result.stderr).lower()


@pytest.mark.parametrize("text", ["zanzibarian", "preZanzibar", "Zanzibar2", "fig-example-com"])
def test_only_whole_words(tmp_path: Path, text: str) -> None:
    assert run(repository(tmp_path, {"a.txt": text.encode()}), WORDS).returncode == 0


def test_comment_lines_are_not_words(tmp_path: Path) -> None:
    words = "# hosts, and other things\n  # Wombat\nquokka-host\n"
    assert run(repository(tmp_path, {"a.txt": b"hosts, wombat"}), words).returncode == 0
    (tmp_path / "a.txt").write_bytes(b"quokka-host")
    assert run(tmp_path, words).returncode == 1


def test_a_word_beside_an_underscore(tmp_path: Path) -> None:
    assert run(repository(tmp_path, {"a.py": b"zanzibar_id = 1"}), WORDS).returncode == 1


@pytest.mark.parametrize(
    "found",
    [
        address(10, 0, 0, 1),
        address(172, 16, 0, 1),
        address(172, 31, 255, 254),
        address(192, 168, 7, 9),
        address(192, 168, 0, 0) + "/23",
        "http://" + address(10, 1, 2, 3) + ":8080/",
    ],
)
def test_finds_private_addresses(tmp_path: Path, found: str) -> None:
    result = run(repository(tmp_path, {"a.yml": f"host: {found}\n".encode()}))
    assert result.returncode == 1
    assert "a.yml:1" in result.stdout
    assert found not in result.stdout


@pytest.mark.parametrize(
    "allowed",
    [
        "192.0.2.10",
        "198.51.100.1",
        "203.0.113.200",
        "127.0.0.1",
        "0.0.0.0",
        "172.32.0.1",
        "8.8.8.8",
        "999.168.1.1",
        "version " + address(10, 0, 0, 1) + ".5",
    ],
)
def test_allows_other_addresses(tmp_path: Path, allowed: str) -> None:
    assert run(repository(tmp_path, {"a.txt": allowed.encode()})).returncode == 0


def test_without_the_list(tmp_path: Path) -> None:
    root = repository(tmp_path, {"a.txt": b"Zanzibar"})
    for words in (None, "", " \n"):
        result = run(root, words)
        assert result.returncode == 0
        assert "PRIVACY_DENYLIST is not set" in result.stdout


def test_with_the_list_there_is_no_notice(tmp_path: Path) -> None:
    result = run(repository(tmp_path, {"a.txt": b"hello"}), WORDS)
    assert result.returncode == 0
    assert "not set" not in result.stdout


def test_checks_file_names_without_printing_them(tmp_path: Path) -> None:
    result = run(repository(tmp_path, {"Zanzibar/a.txt": b"hello"}), WORDS)
    assert result.returncode == 1
    assert "***/a.txt" in result.stdout
    assert "zanzibar" not in result.stdout.lower()


def test_reads_only_tracked_files(tmp_path: Path) -> None:
    root = repository(tmp_path, {"a.txt": b"hello"})
    (root / "local.env").write_text("Zanzibar")
    assert run(root, WORDS).returncode == 0


def test_skips_binary_and_deleted_files_and_survives_other_encodings(tmp_path: Path) -> None:
    root = repository(
        tmp_path,
        {"image.bin": b"\0Zanzibar", "latin.txt": b"caf\xe9 Zanzibar", "gone.txt": b"x"},
    )
    (root / "gone.txt").unlink()
    result = run(root, WORDS)
    assert result.returncode == 1
    assert "latin.txt:1" in result.stdout
    assert "image.bin" not in result.stdout


LOCK = b'package = "some_mcp"\nexclude = ["tools"]\n'
COPIES = [
    "mcp/src/some_mcp/remote.py",
    "mcp/src/some_mcp/logsafe.py",
    "mcp/tests/test_remote.py",
    "mcp/tests/test_authorization.py",
    "mcp/tests/test_logsafe.py",
    "mcp/scripts/sync_shared.py",
]
EXAMPLE = f"host = '{address(192, 168, 7, 9)}'\n".encode()


@pytest.mark.parametrize("name", COPIES)
def test_a_shared_file_may_hold_an_address_but_no_word(tmp_path: Path, name: str) -> None:
    root = repository(tmp_path, {"mcp/shared.lock": LOCK, name: EXAMPLE})
    assert run(root, WORDS).returncode == 0
    (root / name).write_bytes(EXAMPLE + b"Zanzibar " + EXAMPLE)
    result = run(root, WORDS)
    assert result.returncode == 1
    assert result.stdout == f"{name}:2\n"


@pytest.mark.parametrize(
    "name",
    [
        "mcp/shared.lock",
        "mcp/README.md",
        "mcp/src/some_mcp/server.py",
        "mcp/src/some_mcp/tools.py",  # the lock excludes it
        "mcp/src/other_mcp/remote.py",
        "mcp/src/some_mcp/deeper/remote.py",
        "mcp/tests/test_server.py",
        "mcp/tests/conftest.py",
        "src/some_mcp/remote.py",
        "tests/test_remote.py",
        "scripts/sync_shared.py",
    ],
)
def test_an_address_in_any_other_file_is_found(tmp_path: Path, name: str) -> None:
    root = repository(tmp_path, {"mcp/shared.lock": LOCK})
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((LOCK if name == "mcp/shared.lock" else b"") + b"# " + EXAMPLE)
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
    result = run(root)
    assert result.returncode == 1
    assert f"{name}:" in result.stdout


def test_without_a_lock_no_file_is_shared(tmp_path: Path) -> None:
    assert run(repository(tmp_path, {COPIES[0]: EXAMPLE})).returncode == 1


@pytest.mark.parametrize("lock", [b"package = ", b"", b'package = "a"\nexclude = "tools"\n'])
def test_a_broken_lock_fails(tmp_path: Path, lock: bytes) -> None:
    assert run(repository(tmp_path, {"mcp/shared.lock": lock})).returncode == 2


def test_fails_outside_a_repository(tmp_path: Path) -> None:
    assert run(tmp_path / "nothing").returncode == 2


def test_this_repository_and_the_checker_itself_are_clean(tmp_path: Path) -> None:
    result = run(REPO)
    assert result.returncode == 0, result.stdout
    own = {p.name: p.read_bytes() for p in (SCRIPT, Path(__file__))}
    assert run(repository(tmp_path, own)).returncode == 0
