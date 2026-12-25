"""The release workflow, the compose files, and the operator docs.

Nothing here needs Docker. CI starts the compose file for real.
"""

import dataclasses
import os
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from fig import __version__
from fig.config import Settings

ROOT = Path(__file__).resolve().parents[1]
HOST_ONLY = {"FIG_BIND_ADDRESS", "FIG_HOST_MUSIC", "FIG_HOST_DATA"}
# Read by the compose file for the MCP service, and not by fig.
MCP_ONLY = {"FIG_MCP_AUDIENCE", "FIG_MCP_HOST", "FIG_MCP_PORT", "FIG_MCP_WRITES"}


def read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def job(workflow: str, name: str) -> str:
    """The text of one job in a workflow."""
    match = re.search(rf"^  {name}:\n((?:    .*\n|\n)+)", workflow, re.MULTILINE)
    assert match, f"no job {name}"
    return match[1]


def run_script(workflow: str, step: str) -> str:
    """The shell script of the named step."""
    match = re.search(
        rf"- name: {re.escape(step)}\n(?: {{8}}.*\n)*? {{8}}run: \|\n((?: {{10}}.*\n|\n)+)",
        workflow,
    )
    assert match, f"no step {step}"
    return "".join(line[10:] or "\n" for line in match[1].splitlines(keepends=True))


def code_blocks(document: str, language: str) -> list[str]:
    return re.findall(rf"^```{language}\n(.*?)^```$", document, re.MULTILINE | re.DOTALL)


def test_the_mcp_service_has_the_same_version() -> None:
    assert f'__version__ = "{__version__}"' in read("mcp/src/fig_mcp/__init__.py")


def test_ci_checks_the_mcp_service_apart_from_the_app() -> None:
    mcp = job(read(".github/workflows/ci.yml"), "mcp")
    assert "name: MCP\n" in mcp
    assert "make setup-mcp" in mcp
    assert "make -j check-mcp" in mcp

    def planned(target: str) -> str:
        """What make would run."""
        return subprocess.run(
            ["make", "-n", target], cwd=ROOT, capture_output=True, text=True, check=True
        ).stdout

    assert "check_shared.sh" in planned("check-mcp")
    assert "sync_shared.py --check" in read("scripts/check_shared.sh")
    assert "mcp" not in planned("check").replace(str(ROOT), "")


def test_release_runs_only_on_version_tags() -> None:
    trigger = read(".github/workflows/release.yml").split("\npermissions:")[0]
    assert 'on:\n  push:\n    tags: ["v*"]\n' in trigger
    assert "branches" not in trigger
    assert "pull_request" not in trigger


def test_release_runs_the_ci_checks_before_it_pushes() -> None:
    release = read(".github/workflows/release.yml")
    assert "uses: ./.github/workflows/ci.yml" in job(release, "checks")
    assert re.search(r"needs: \[version, checks\]", job(release, "publish"))
    assert re.search(r"^  workflow_call:$", read(".github/workflows/ci.yml"), re.MULTILINE)


def test_only_the_publish_job_can_push() -> None:
    release = read(".github/workflows/release.yml")
    assert "\npermissions:\n  contents: read\n" in release
    assert release.count("packages: write") == 1
    assert "packages: write" in job(release, "publish")
    assert "docker push" in job(release, "publish")
    ci = read(".github/workflows/ci.yml")
    assert "docker push" not in ci
    assert "packages:" not in ci


def test_third_party_actions_are_pinned_by_commit() -> None:
    for workflow in (ROOT / ".github/workflows").glob("*.yml"):
        for used in re.findall(r"uses: (.+)", workflow.read_text(encoding="utf-8")):
            if used.startswith(("actions/", "./")):
                continue
            assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40} # v[\w.]+", used), used


@pytest.mark.parametrize(("tag", "passes"), [(f"v{__version__}", True), ("v0.0.0-other", False)])
def test_the_tag_must_match_the_version(tag: str, passes: bool) -> None:
    script = run_script(read(".github/workflows/release.yml"), "Check the tag against the version")
    result = subprocess.run(
        ["bash", "-eo", "pipefail", "-c", script],
        cwd=ROOT,
        env={**os.environ, "GITHUB_REF_NAME": tag},
        capture_output=True,
    )
    assert (result.returncode == 0) is passes, result.stdout


def test_compose_runs_this_version_with_the_limits() -> None:
    compose = read("deploy/compose.yaml")
    for line in (
        f"image: ghcr.io/sdnick484/fig:{__version__}\n",
        "mem_limit: 512m\n",
        "read_only: true\n",
        "cap_drop: [ALL]\n",
        'security_opt: ["no-new-privileges:true"]\n',
        "restart: unless-stopped\n",
        "stop_grace_period: 30s\n",
        "- /tmp:size=64m\n",
        "env_file: fig.env\n",
        '- "${FIG_BIND_ADDRESS:-127.0.0.1}:8080:8080"\n',
        "target: /music\n        read_only: true\n",
        ':/data"\n',
    ):
        assert line in compose, line
    # The image brings the health check.
    assert "HEALTHCHECK" in read("Dockerfile")
    assert "disable: true" not in compose


def test_ci_starts_the_compose_file() -> None:
    script = run_script(read(".github/workflows/ci.yml"), "Start it with the compose file")
    for part in ("docker compose config --quiet", "docker compose up -d", "/api/health", "/proc/"):
        assert part in script, part


def test_the_example_env_file_is_usable() -> None:
    lines = read("deploy/fig.env.example").splitlines()
    values = dict(line.split("=", 1) for line in lines if line.startswith("FIG_"))
    named = set(re.findall(r"^#?\s?(FIG_[A-Z_]+)=", read("deploy/fig.env.example"), re.MULTILINE))
    settings = {f"FIG_{field.name.upper()}" for field in dataclasses.fields(Settings)}
    assert named <= settings | HOST_ONLY | MCP_ONLY
    assert HOST_ONLY | {"FIG_ALLOWED_HOSTS"} <= set(values)
    hosts = Settings.from_env(values).allowed_hosts
    assert {"localhost", "127.0.0.1", "fig.example.com"} <= set(hosts)
    # The container's own paths stay as the image sets them.
    assert not named & {"FIG_MUSIC_DIR", "FIG_DATA_DIR", "FIG_WEB_DIR"}


def test_the_documented_backup_command_copies_a_live_database(tmp_path: Path) -> None:
    command = next(b for b in code_blocks(read("docs/backup.md"), "sh") if "src.backup" in b)
    script = re.search(r"python -c '\n(.*?)'\n", command, re.DOTALL)
    assert script
    live = sqlite3.connect(tmp_path / "fig.db")
    try:
        live.execute("PRAGMA journal_mode = WAL")
        live.execute("CREATE TABLE plays (n INTEGER)")
        live.execute("INSERT INTO plays VALUES (7)")
        live.commit()
        result = subprocess.run(
            [sys.executable, "-c", script[1]],
            env={**os.environ, "FIG_DATA_DIR": str(tmp_path)},
            capture_output=True,
            text=True,
            check=True,
        )
    finally:
        live.close()
    assert result.stdout == "ok\n"
    copy = tmp_path / "fig-backup.db"
    assert not copy.with_name(copy.name + "-wal").exists()
    restored = sqlite3.connect(copy)
    try:
        assert restored.execute("SELECT n FROM plays").fetchall() == [(7,)]
    finally:
        restored.close()


def test_the_documented_backup_command_fails_without_a_database(tmp_path: Path) -> None:
    command = next(b for b in code_blocks(read("docs/backup.md"), "sh") if "src.backup" in b)
    script = re.search(r"python -c '\n(.*?)'\n", command, re.DOTALL)
    assert script
    result = subprocess.run(
        [sys.executable, "-c", script[1]],
        env={**os.environ, "FIG_DATA_DIR": str(tmp_path)},
        capture_output=True,
    )
    assert result.returncode != 0
    assert not (tmp_path / "fig.db").exists()


def test_the_documented_restore_replaces_the_database(tmp_path: Path) -> None:
    command = next(b for b in code_blocks(read("docs/backup.md"), "sh") if "cat >" in b)
    script = re.search(r"sh -c '(.*?)' < ", command, re.DOTALL)
    assert script
    for name in ("fig.db", "fig.db-wal", "fig.db-shm"):
        (tmp_path / name).write_bytes(b"old")
    subprocess.run(
        ["sh", "-c", script[1].replace("/data", str(tmp_path))], input=b"new", check=True
    )
    assert (tmp_path / "fig.db").read_bytes() == b"new"
    assert (tmp_path / "fig.db.before-restore").read_bytes() == b"old"
    assert not (tmp_path / "fig.db-wal").exists()
    assert (tmp_path / "fig.db-wal.before-restore").read_bytes() == b"old"


def test_the_documented_backup_of_chosen_covers_can_be_restored(tmp_path: Path) -> None:
    blocks = [b for b in code_blocks(read("docs/backup.md"), "sh") if "chosen-covers" in b]
    save = re.search(r"sh -c '(.*?)' > ", blocks[0])
    restore = re.search(r"sh -c '([^']*tar -xf -)' < ", blocks[1])
    assert save and restore

    def run(command: str, folder: Path, data: bytes = b"") -> bytes:
        script = command.replace("/data", str(folder))
        return subprocess.run(["sh", "-c", script], input=data, stdout=-1, check=True).stdout

    old, new = tmp_path / "old", tmp_path / "new"
    old.mkdir()
    new.mkdir()
    run(restore[1], new, run(save[1], old))  # nobody has chosen a cover
    assert list((new / "chosen-covers").iterdir()) == []
    (old / "chosen-covers/one").write_bytes(b"one")
    (new / "chosen-covers/two").write_bytes(b"two")
    run(restore[1], new, run(save[1], old))
    assert [path.name for path in (new / "chosen-covers").iterdir()] == ["one"]
    assert (new / "chosen-covers.before-restore/two").read_bytes() == b"two"


def test_install_covers_mounts_ownership_and_updating() -> None:
    install = read("docs/install.md")
    fstab = "\n".join(code_blocks(install, "fstab"))
    assert re.search(r"^192\.0\.2\.\d+:\S+\s+/mnt/music\s+nfs4\s+ro,_netdev", fstab, re.MULTILINE)
    assert re.search(r"^/\S+\s+/mnt/music\s+none\s+bind,ro", fstab, re.MULTILINE)
    for part in ("110001", "unavailable", "FIG_ALLOWED_HOSTS", "docker compose pull"):
        assert part in install, part


def test_remote_access_links_the_terms() -> None:
    remote = read("docs/remote-access.md")
    for link in (
        "https://www.cloudflare.com/service-specific-terms-application-services/",
        "https://developers.cloudflare.com/fundamentals/reference/policies-compliances/"
        "delivering-videos-with-cloudflare/",
        "https://tailscale.com/docs/features/tailscale-serve",
    ):
        assert link in remote, link
    assert "port forward" in remote


@pytest.mark.parametrize("name", ["install", "remote-access", "backup", "mcp"])
def test_docs_are_for_openrc_and_plain_punctuation(name: str) -> None:
    text = read(f"docs/{name}.md")
    assert not re.search(r"systemctl|systemd|\bnano\b|\bapt\b|apt-get|[\u2013\u2014]", text)


def service(compose: str, name: str) -> str:
    """The text of one service in the compose file."""
    match = re.search(rf"^  {name}:\n((?:    .*\n|\n)+)", compose, re.MULTILINE)
    assert match, f"no service {name}"
    return match[1]


def test_compose_runs_the_mcp_service_only_on_request_and_locked_down() -> None:
    compose = read("deploy/compose.yaml")
    mcp = service(compose, "fig-mcp")
    for line in (
        "profiles: [mcp]\n",
        f"image: ghcr.io/sdnick484/fig-mcp:{__version__}\n",
        "mem_limit: 128m\n",
        "read_only: true\n",
        "cap_drop: [ALL]\n",
        'security_opt: ["no-new-privileges:true"]\n',
        "restart: unless-stopped\n",
        "init: true\n",
        'max-size: "10m"\n',
        'max-file: "3"\n',
        "FIG_URL: http://fig:8080\n",
        'FIG_MCP_SECRET: "${FIG_MCP_SECRET:-}"\n',
        'CF_ACCESS_AUD: "${FIG_MCP_AUDIENCE:-}"\n',
        '- "127.0.0.1:${FIG_MCP_PORT:-8081}:8081"\n',
    ):
        assert line in mcp, line
    # No volume, no settings file with everything in it, and no network but the project's own,
    # which only fig shares. So fig itself is as it was.
    assert not re.search(r"^ {4}(volumes|env_file|networks|network_mode|extra_hosts):", mcp, re.M)
    assert "profiles:" not in service(compose, "fig")
    assert "networks:" not in compose
    # Fig's own audience is never given to the service: its application is another one.
    assert "FIG_ACCESS_AUDIENCE" not in mcp


def test_the_mcp_image_is_pinned_unprivileged_and_checked() -> None:
    main, mcp = read("Dockerfile"), read("mcp/Dockerfile")
    base = re.search(r"^FROM (python:\S+)$", main, re.MULTILINE)
    assert base and f"FROM {base[1]}\n" in mcp
    assert "--only-binary=:all: -r requirements.lock" in mcp
    assert "COPY mcp/requirements.lock ./\n" in mcp
    assert "adduser -D -H -u 10001" in mcp
    assert "\nUSER fig\n" in mcp
    assert "HEALTHCHECK" in mcp and "/healthz" in mcp
    assert 'CMD ["python", "-m", "fig_mcp.http"]' in mcp
    allowed = read(".dockerignore").splitlines()
    for source in re.findall(r"^COPY (mcp/.+) \S+$", mcp, re.MULTILINE):
        for path in source.split():
            assert f"!{path.rstrip('/')}" in allowed, path


def test_the_example_env_file_leaves_the_mcp_service_off() -> None:
    example = read("deploy/fig.env.example")
    assert "\nFIG_MCP_SECRET=\n" in example
    assert "\n# COMPOSE_PROFILES=mcp\n" in example
    assert not re.search(r"^COMPOSE_PROFILES", example, re.MULTILINE)


def test_ci_starts_the_mcp_service_beside_fig() -> None:
    ci = read(".github/workflows/ci.yml")
    assert "docker build -f mcp/Dockerfile -t fig-mcp:ci ." in job(ci, "image")
    script = run_script(ci, "Start the MCP service beside it")
    for part in ("COMPOSE_PROFILES=mcp", "--wait", "/healthz", "/mcp", "403", "/api/mcp/profile"):
        assert part in script, part
    assert "openssl rand -hex 32" in script


def test_release_publishes_the_mcp_image_with_the_same_version() -> None:
    publish = run_script(read(".github/workflows/release.yml"), "Build and push")
    assert "-f mcp/Dockerfile \\\n" in publish
    assert '-t "$image-mcp:$version" -t "$image-mcp:latest" .' in publish
    for tag in ("$version", "latest"):
        assert f'docker push "$image-mcp:{tag}"' in publish


def test_the_mcp_guide_covers_setup_sign_in_and_removal() -> None:
    guide = read("docs/mcp.md")
    for part in (
        "openssl rand -hex 32",
        "Managed OAuth",
        "https://claude.ai/api/mcp/auth_callback",
        "https://fig-mcp.example.com/mcp",
        "FIG_ALLOWED_HOSTS",
        "Email for remote sign-in",
        "COMPOSE_PROFILES=mcp",
        "FIG_MCP_WRITES=playlists",
        "Application Audience",
        "docker compose --profile mcp rm",
        "remote-access.md#the-mcp-service",
        "https://developers.cloudflare.com/cloudflare-one/access-controls/applications/"
        "http-apps/managed-oauth/",
        "https://claude.com/docs/connectors/custom/add-unlisted",
    ):
        assert part in guide, part
    remote = read("docs/remote-access.md")
    assert "## The MCP service\n" in remote
    for part in ("http://127.0.0.1:8081", "http://fig-mcp:8081", "docker network connect"):
        assert part in remote, part
    assert "(mcp.md)" in read("docs/install.md")
