"""Reads .pls and .m3u files, which hold the addresses of a station."""

import re

TYPES = frozenset(
    {
        "audio/x-scpls",
        "audio/scpls",
        "application/pls+xml",
        "audio/x-mpegurl",
        "audio/mpegurl",
        "application/x-mpegurl",
        "application/mpegurl",
        "application/vnd.apple.mpegurl",
    }
)
_BOM = b"\xef\xbb\xbf"
# Some servers send a file that is only an address as plain text.
_STARTS = (b"[playlist]", b"#extm3u", b"http://", b"https://")
_LONGEST = max(map(len, _STARTS))
_MAX_SPACE = 1024  # before the first of these
_PLS_LINE = re.compile(r"file[0-9]+\s*=(.*)", re.IGNORECASE)


def begins(data: bytes | bytearray) -> bool | None:
    """Whether a file that begins like this is one, or None while it is too short to tell."""
    start = bytes(data[: len(_BOM)])
    if len(start) < len(_BOM) and _BOM.startswith(start):
        return None
    rest = bytes(data[:_MAX_SPACE]).removeprefix(_BOM).lstrip()[:_LONGEST].lower()
    if rest.startswith(_STARTS):
        return True
    if len(data) >= _MAX_SPACE:
        return False
    return None if any(known.startswith(rest) for known in _STARTS) else False


def is_hls(data: bytes | bytearray) -> bool:
    return b"#ext-x-" in data.lower()


def addresses(data: bytes | bytearray, cut_off: bool = False) -> list[str]:
    """The addresses in the file, in its order. Nothing about them is checked.

    With `cut_off`, the file goes on after the data, and its last line is left out.
    """
    try:
        text = data.decode("utf-8-sig", "ignore" if cut_off else "strict")
    except UnicodeDecodeError:
        text = data.decode("cp1252", "replace")
    lines = [line.strip() for line in re.split(r"[\r\n]", text)]
    if cut_off:
        del lines[-1]
    lines = [line for line in lines if line]
    if any(line.lower() == "[playlist]" for line in lines[:1]):
        found = [match[1].strip() for line in lines if (match := _PLS_LINE.fullmatch(line))]
        return [address for address in found if address]
    return [line for line in lines if not line.startswith("#")]
