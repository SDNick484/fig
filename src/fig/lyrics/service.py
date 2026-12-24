"""The lyrics of a track: local ones first, then the providers'."""

from dataclasses import dataclass
from typing import Literal

from fig.config import Settings
from fig.db import Database
from fig.lyrics.local import find_local
from fig.lyrics.lrc import LrcLine, Words, timed_words, untimed_words
from fig.providers.base import Found, LyricsPayload, TryLater, track_query
from fig.providers.service import ProviderService

Status = Literal["found", "none", "later"]


@dataclass(frozen=True, slots=True)
class Lyrics:
    status: Status
    instrumental: bool = False
    plain: str = ""  # always filled when there are words
    lines: list[LrcLine] | None = None
    source: str = ""


def find_lyrics(
    db: Database, settings: Settings, providers: ProviderService, track_id: int
) -> Lyrics | None:
    """The lyrics, or None when there is no such track. It blocks."""
    with db.read() as conn:
        query = track_query(conn, track_id)
        row = conn.execute("SELECT path FROM tracks WHERE id = ?", (track_id,)).fetchone()
    if query is None or row is None:
        return None

    local = find_local(settings.music_dir, row["path"])
    if local is not None:
        return Lyrics("found", False, local.plain, local.lines, local.source)

    result = providers.lookup("lyrics", query)
    if isinstance(result, Found):
        return _from_provider(result.value)
    return Lyrics("later" if isinstance(result, TryLater) else "none")


def _from_provider(payload: LyricsPayload) -> Lyrics:
    words = (
        timed_words(payload.lrc or "")
        or untimed_words(payload.plain)
        # An LRC that cannot be timed, and no plain text: its words are still words.
        or untimed_words(payload.lrc or "")
    )
    if words is None:
        if not payload.instrumental:
            return Lyrics("none")
        words = Words("")
    return Lyrics("found", payload.instrumental, words.plain, words.lines, payload.source)
