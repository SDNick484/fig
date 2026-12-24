"""The two requests that fig makes to ListenBrainz, and what a listen looks like there.

Described at https://listenbrainz.readthedocs.io/en/latest/users/api/core.html.

The token goes into one header and nowhere else. Nothing here logs, and no exception
that leaves this module holds the token.
"""

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

import httpx

from fig import __version__
from fig.config import Settings
from fig.db import Database
from fig.providers.http import RETRY_SECONDS, ProviderHttp, Unavailable
from fig.providers.service import ProviderService

NAME = "listenbrainz"
ROOT = "https://api.listenbrainz.org/1"
# Their limits, for one listen and for the time of one.
MOST_LISTEN_BYTES = 10_240
EARLIEST = 1_033_430_400
# A large batch takes them a while. Giving up early would send all of it again.
SUBMIT_TIMEOUT = httpx.Timeout(60.0, connect=5.0)
_LONGEST_WAIT = 24 * 3600.0

# What can be in a header without breaking it. Their tokens are UUIDs, which they do not promise.
_TOKEN = re.compile(r"[\x21-\x7e]{1,200}")
_UUID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")


class TooManyRequests(Unavailable):
    """They ask for a pause of `seconds`. Not a failure."""


@dataclass(frozen=True, slots=True)
class Play:
    """What ListenBrainz is told about a play. Nothing about the listener or the file."""

    event_id: str  # stays here
    started_at: int
    title: str
    artist: str
    album: str
    length_ms: int | None
    mb_artist_id: str
    mb_release_id: str
    mb_release_group_id: str
    mb_recording_id: str

    def listen(self) -> bytes:
        """The JSON of one listen. A key without a value is left out."""
        info: dict[str, object] = {
            "media_player": "fig",
            "media_player_version": __version__,
            "submission_client": "fig",
            "submission_client_version": __version__,
        }
        if self.length_ms is not None and self.length_ms > 0:
            info["duration_ms"] = self.length_ms
        if _UUID.fullmatch(self.mb_artist_id):
            info["artist_mbids"] = [self.mb_artist_id]
        for key, value in (
            ("release_mbid", self.mb_release_id),
            ("release_group_mbid", self.mb_release_group_id),
            ("recording_mbid", self.mb_recording_id),
        ):
            if _UUID.fullmatch(value):
                info[key] = value
        track: dict[str, object] = {"artist_name": self.artist, "track_name": self.title}
        if self.album.strip():
            track["release_name"] = self.album
        track["additional_info"] = info
        listen = {"listened_at": self.started_at, "track_metadata": track}
        return json.dumps(listen, ensure_ascii=False, separators=(",", ":")).encode()


def usable_token(token: str) -> bool:
    """Whether the text can be a token at all."""
    return _TOKEN.fullmatch(token) is not None


def _wait(response: httpx.Response) -> float:
    value = response.headers.get("x-ratelimit-reset-in", "").strip()
    if not (value.isascii() and value.isdigit()):
        return RETRY_SECONDS
    return min(max(float(value), 1.0), _LONGEST_WAIT)


class ListenBrainz:
    """It blocks while it waits, so it must not be called from an `async def` function."""

    def __init__(self, http: ProviderHttp) -> None:
        self._http = http

    def user_name(self, token: str) -> str | None:
        """The account the token belongs to, or None if they do not know it.

        Raises Unavailable when they give no clear answer.
        """
        if not usable_token(token):
            return None
        response = self._http.send("GET", f"{ROOT}/validate-token", _authorization(token))
        if response.status_code == 401:
            return None
        self._check(response)
        try:
            answer = json.loads(response.content)
        except ValueError:
            answer = None
        match answer:
            case {"valid": False}:
                return None
            case {"valid": True, "user_name": str(name)} if name.strip():
                return name
        raise Unavailable("an answer that makes no sense")

    def submit(self, token: str, listens: Sequence[bytes]) -> Literal["ok", "token", "listens"]:
        """Send listens. Says "ok" when they have them all, or else what they refused.

        Raises TooManyRequests, or Unavailable for any other answer or none. Then they may
        still have the listens.
        """
        kind = b"single" if len(listens) == 1 else b"import"
        body = b'{"listen_type":"%s","payload":[%s]}' % (kind, b",".join(listens))
        headers = {**_authorization(token), "Content-Type": "application/json"}
        response = self._http.send(
            "POST", f"{ROOT}/submit-listens", headers, body, timeout=SUBMIT_TIMEOUT
        )
        if response.status_code == 401:
            return "token"
        if response.status_code in (400, 413):
            return "listens"
        self._check(response)
        return "ok"

    @staticmethod
    def _check(response: httpx.Response) -> None:
        if response.status_code == 429:
            raise TooManyRequests("status 429", _wait(response))
        if response.status_code != 200:
            raise Unavailable(f"status {response.status_code}")


def _authorization(token: str) -> dict[str, str]:
    return {"Authorization": f"Token {token}"}


def connect_to_network(db: Database, settings: Settings) -> ListenBrainz:
    """With the limits and the rules that all of fig's requests have."""
    return ListenBrainz(ProviderService(db, settings).http(NAME))
