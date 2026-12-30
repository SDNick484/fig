"""Radio Browser, a free public directory of stations: https://api.radio-browser.info.

Two requests are made of it: a search by name, and one station by its id. Nothing else
leaves, and the routes that count a play or a vote are never used.

All that it answers is data from outside. An address from it is stored only after the
fetcher has tried it, like one that someone typed. Nothing here logs what was asked.
"""

import logging
import random
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from fig.radio.fetch import Kind, clean_name, normal

NAME = "radio_browser"
# Where the list of servers is. Only names under the same domain are used from it.
_LIST = "https://all.api.radio-browser.info/json/servers"
_SERVER = re.compile(r"[a-z0-9-]{1,63}\.api\.radio-browser\.info")
_UUID = re.compile(r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
LIST_SECONDS = 24 * 60 * 60
MOST_SERVERS = 2  # that are asked, when the first does not answer
MOST_RESULTS = 30
_ASKED_FOR = 60  # more than are shown, as some are left out
_MOST_COUNTRY = 100
_KINDS: dict[str, Kind] = {"MP3": "mp3", "AAC": "aac", "AAC+": "aac"}

log = logging.getLogger(__name__)


class Unanswered(Exception):
    """The directory does not answer."""


class Http(Protocol):
    def get(self, url: str, params: Mapping[str, str | int] | None = None) -> Any: ...


# Gives the requests of one provider name: a server that asks for a pause backs off alone.
Client = Callable[[str], Http]


@dataclass(frozen=True)
class Entry:
    """A station of the directory."""

    id: str
    name: str
    kind: Kind
    bitrate: int | None  # kbps
    country: str
    addresses: tuple[str, ...]  # for the server only: as entered, and after redirects
    playable: bool  # the directory does not mark it as broken or as HLS


def is_id(text: str) -> bool:
    return _UUID.fullmatch(text) is not None


def _text(value: object) -> str:
    """As a station's name is cleaned. A JSON string may hold half a character."""
    return clean_name(value.encode("utf-8", "replace")) if isinstance(value, str) else ""


def _entry(item: object) -> Entry | None:
    if not isinstance(item, dict):
        return None
    station_id, name = item.get("stationuuid"), _text(item.get("name"))
    if not isinstance(station_id, str) or not is_id(station_id) or not name:
        return None
    addresses = tuple(
        address
        for key in ("url", "url_resolved")
        if isinstance(value := item.get(key), str) and (address := normal(value))
    )
    if not addresses:
        return None
    bitrate, codec = item.get("bitrate"), item.get("codec")
    return Entry(
        id=station_id.lower(),
        name=name,
        kind=_KINDS.get(codec.upper(), "other") if isinstance(codec, str) else "other",
        bitrate=bitrate if type(bitrate) is int and 0 < bitrate < 10_000 else None,
        country=_text(item.get("country"))[:_MOST_COUNTRY],
        addresses=addresses,
        playable=not item.get("hls") and item.get("lastcheckok") != 0,
    )


def _json(http: Http, url: str, params: Mapping[str, str | int] | None = None) -> list[Any]:
    """The list that a request is answered with. Raises Unanswered."""
    try:
        response = http.get(url, params)
        if response.status_code == 200:
            data = response.json()
            if isinstance(data, list):
                return data
        problem = f"status {response.status_code}"
    except Exception as error:  # its text may quote the address, with the words in it
        problem = getattr(error, "reason", type(error).__name__)
    log.warning("radio directory: no answer (%s)", problem)
    raise Unanswered


class Directory:
    """The requests, and the list of servers that they go to. Blocks."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._servers: tuple[str, ...] = ()
        self._until = 0.0

    def _server_list(self, client: Client) -> list[str]:
        if not self._servers or self._clock() >= self._until:
            try:
                found = _json(client(NAME), _LIST)
                names = [item.get("name") for item in found if isinstance(item, dict)]
                usable = tuple(
                    dict.fromkeys(
                        name for name in names if isinstance(name, str) and _SERVER.fullmatch(name)
                    )
                )
                if not usable:
                    log.warning("radio directory: its list names no server")
                    raise Unanswered
                self._servers, self._until = usable, self._clock() + LIST_SECONDS
            except Unanswered:
                if not self._servers:  # an old list is better than none
                    raise
        servers = list(self._servers)
        random.shuffle(servers)  # as the directory asks, to spread the requests
        return servers

    def _ask(self, client: Client, path: str, params: Mapping[str, str | int]) -> list[Entry]:
        for server in self._server_list(client)[:MOST_SERVERS]:
            try:
                found = _json(client(f"{NAME}:{server}"), f"https://{server}{path}", params)
            except Unanswered:
                continue
            return [entry for entry in map(_entry, found) if entry is not None]
        raise Unanswered

    def search(self, client: Client, words: str) -> list[Entry]:
        """Up to MOST_RESULTS stations with these words in their name, the most heard first."""
        params: dict[str, str | int] = {
            "name": words,
            "hidebroken": "true",
            "order": "clickcount",
            "reverse": "true",
            "limit": _ASKED_FOR,
        }
        found = self._ask(client, "/json/stations/search", params)
        return [entry for entry in found if entry.playable][:MOST_RESULTS]

    def find(self, client: Client, station_id: str) -> Entry | None:
        """One station by its id, which must be one (see is_id)."""
        found = self._ask(client, "/json/stations/byuuid", {"uuids": station_id})
        return next((entry for entry in found if entry.id == station_id.lower()), None)
