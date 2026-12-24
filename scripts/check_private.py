#!/usr/bin/env python3
"""Fail when a tracked file holds a private word or a private network address.

Usage: check_private.py [repository]

Words come from PRIVACY_DENYLIST, separated by lines or commas, and match whole
words in any case. A line that starts with # is a comment. A hit prints file:line
and never what matched.

The files that mcp/shared.lock covers are copies of public ones, with made-up private
addresses as examples. Only their addresses are not checked, and their words are.
"""

import ipaddress
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

# The RFC 1918 networks, written as numbers so this file passes its own check.
PRIVATE = tuple(
    ipaddress.ip_network((first << 24 | second << 16, prefix))
    for first, second, prefix in ((10, 0, 8), (172, 16, 12), (192, 168, 16))
)
# Four numbers that are not part of a longer dotted number, such as a version.
ADDRESS = re.compile(r"(?<![0-9.])(?:[0-9]{1,3}\.){3}[0-9]{1,3}(?![0-9]|\.[0-9])")

MCP = "mcp"
SYNC_SCRIPT = f"{MCP}/scripts/sync_shared.py"
# The copies that each shared module brings into mcp/. A module that is not listed here has
# its addresses checked like any other file. `make check-mcp` refuses a copy that was edited.
SHARED_MODULES = {
    "remote": ("src/{package}/remote.py", "tests/test_remote.py", "tests/test_authorization.py"),
    "logsafe": ("src/{package}/logsafe.py", "tests/test_logsafe.py"),
    "tools": ("src/{package}/tools.py", "tests/test_tool_annotations.py"),
}


def shared_files(root: Path) -> frozenset[str]:
    """The files that mcp/shared.lock covers. Raises ValueError for a broken lock."""
    try:
        lock = tomllib.loads((root / MCP / "shared.lock").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return frozenset()
    package, excluded = lock.get("package"), lock.get("exclude", [])
    if not isinstance(package, str) or not isinstance(excluded, list):
        raise ValueError("mcp/shared.lock")
    copies = {
        f"{MCP}/{copy.format(package=package)}"
        for module, targets in SHARED_MODULES.items()
        if module not in excluded
        for copy in targets
    }
    return frozenset(copies | {SYNC_SCRIPT})


def word_pattern(listed: str) -> re.Pattern[str] | None:
    lines = [line for line in listed.splitlines() if not line.lstrip().startswith("#")]
    split = {word.strip() for line in lines for word in line.split(",")}
    words = sorted(split - {""}, key=len, reverse=True)
    if not words:
        return None
    # Letters and digits continue a word; underscores and punctuation do not.
    alternatives = "|".join(map(re.escape, words))
    return re.compile(rf"(?<![^\W_])(?:{alternatives})(?![^\W_])", re.IGNORECASE)


def private_address(line: str) -> bool:
    for match in ADDRESS.finditer(line):
        try:
            address = ipaddress.ip_address(match[0])
        except ValueError:
            continue
        if any(address in network for network in PRIVATE):
            return True
    return False


def tracked_files(root: Path) -> list[str]:
    listing = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-z"], capture_output=True, check=True
    )
    return [os.fsdecode(name) for name in listing.stdout.split(b"\0") if name]


def content(path: Path) -> str | None:
    """The text to check, or None for a binary file or one that is not there."""
    if path.is_symlink():
        return os.readlink(path)
    if not path.is_file():
        return None
    data = path.read_bytes()
    if b"\0" in data:
        return None
    return data.decode("utf-8", errors="replace")


def check(root: Path, words: re.Pattern[str] | None) -> list[str]:
    hits = []
    shared = shared_files(root)
    for name in tracked_files(root):
        shown = words.sub("***", name) if words else name
        shown = shown.encode("utf-8", errors="replace").decode()
        if shown != name and words and words.search(name):
            hits.append(f"{shown}: the file name")
        text = content(root / name)
        if text is None:
            continue
        for number, line in enumerate(text.split("\n"), start=1):
            if (name not in shared and private_address(line)) or (words and words.search(line)):
                hits.append(f"{shown}:{number}")
    return hits


def main(arguments: list[str]) -> int:
    root = Path(arguments[0]) if arguments else Path(__file__).resolve().parents[1]
    words = word_pattern(os.environ.get("PRIVACY_DENYLIST", ""))
    if words is None:
        print("notice: PRIVACY_DENYLIST is not set, so only private addresses are checked")
    try:
        hits = check(root, words)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(
            f"check_private: cannot read the repository ({type(error).__name__})", file=sys.stderr
        )
        return 2
    for hit in hits:
        print(hit)
    if hits:
        print(f"check_private: {len(hits)} private match(es)", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
