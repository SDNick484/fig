"""Ask the providers of a kind, through the cache.

Routes use request.app.state.providers. A process without a request, such as the job
worker, makes its own with ProviderService(db, settings), so making one per job is safe.

Rate limits and back-off are shared by every service with the same data folder, also in
another process, and are kept over a restart of fig. Lookups in flight are shared only
within a process.

With patient=True, requests let those of other services go first and wait longer for
their turn: up to a minute for each request. That is for background work, not for a
route. `check` runs before each request and about once a second during such a wait. To
end the lookup, it raises a BaseException that is not an Exception: any other counts as
a provider that failed.

Both `lookup` and ProviderHttp block, so call them from `def` routes or job handlers,
never from `async def`.
"""

import logging
import socket
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any, cast

import httpx

from fig.config import Settings
from fig.db import Database
from fig.providers.base import Found, NotFound, Provider, Result, TrackQuery, TryLater
from fig.providers.cache import ProviderCache
from fig.providers.http import (
    RETRY_SECONDS,
    Limits,
    ProviderHttp,
    PublicOnlyTransport,
    Resolve,
    Unavailable,
    network_transport,
)
from fig.providers.registry import load_providers

log = logging.getLogger(__name__)


class Flight:
    """One request that other callers of the same lookup wait for."""

    def __init__(self) -> None:
        self.done = threading.Event()
        self.result: Result[Any] = TryLater(RETRY_SECONDS)
        self.waiters = 0


class Shared:
    """What the services with one data folder have in common in this process."""

    def __init__(self, limits: Limits | None = None) -> None:
        self.limits = limits or Limits()
        self.lock = threading.Lock()
        self.flights: dict[tuple[str, str, str, bool], Flight] = {}


_shared_lock = threading.Lock()
_shared: dict[Path, Shared] = {}  # by data folder


def _shared_for(data_dir: Path) -> Shared:
    with _shared_lock:
        if data_dir not in _shared:
            _shared[data_dir] = Shared(Limits(file=data_dir / "locks" / "limits.json"))
        return _shared[data_dir]


class ProviderService:
    def __init__(
        self,
        db: Database,
        settings: Settings,
        *,
        providers: Sequence[Provider[Any]] | None = None,
        transport: httpx.BaseTransport | None = None,
        resolve: Resolve = socket.getaddrinfo,
        shared: Shared | None = None,
        now: Callable[[], float] = time.time,
        patient: bool = False,
        check: Callable[[], None] | None = None,
    ) -> None:
        if providers is None:
            providers = cast("list[Provider[Any]]", load_providers())
        self._providers = tuple(providers)
        self._settings = settings
        self._database = str(db.path)
        self._cache = ProviderCache(db, now)
        self._transport = PublicOnlyTransport(transport or network_transport(), resolve)
        self._shared = shared or _shared_for(settings.data_dir)
        self._now = now
        self._patient = patient
        self._check = check

    def http(
        self,
        name: str,
        min_interval: float = 0.0,
        *,
        patient: bool = False,
        check: Callable[[], None] | None = None,
    ) -> ProviderHttp:
        """For a request outside `lookup`, such as a thumbnail, under the same rules.

        With providers turned off, its requests raise Unavailable. `patient` and `check` are
        as for the whole service, for this one.
        """
        return ProviderHttp(
            self._transport,
            self._shared.limits,
            name,
            min_interval,
            enabled=self._settings.providers_enabled,
            now=self._now,
            patient=patient or self._patient,
            check=check or self._check,
        )

    def lookup(self, kind: str, query: TrackQuery) -> Result[Any]:
        """The first Found, asking the providers of `kind` in registry order.

        Failing that, TryLater with the shortest wait if any provider said so, and
        NotFound otherwise. Each provider's own answer is cached, never the overall
        one. With providers turned off, only the cache answers.
        """
        query = replace(query, language=self._settings.wiki_language)
        waits: list[float] = []
        for provider in self._providers:
            if provider.kind != kind:
                continue
            try:
                result = self._ask(provider, query)
            except Exception as error:
                result = self._failed(provider, error)
            if isinstance(result, Found):
                return result
            if isinstance(result, TryLater):
                waits.append(result.seconds)
        return TryLater(min(waits)) if waits else NotFound()

    def _ask(self, provider: Provider[Any], query: TrackQuery) -> Result[Any]:
        key = provider.cache_key(query)
        cached = self._cache.get(provider.name, key)
        if cached is not None:
            return cached
        if not self._settings.providers_enabled:
            return NotFound()

        # Someone who is searching must not wait for a patient lookup.
        flight_key = (self._database, provider.name, key, self._patient)
        with self._shared.lock:
            flight = self._shared.flights.get(flight_key)
            leading = flight is None
            if flight is None:
                flight = self._shared.flights[flight_key] = Flight()
            else:
                flight.waiters += 1
        if not leading:
            flight.done.wait()
            return flight.result
        try:
            # The last flight may have landed between the look above and this one.
            flight.result = self._cache.get(provider.name, key) or self._fetch(provider, key, query)
            return flight.result
        finally:
            with self._shared.lock:
                del self._shared.flights[flight_key]
            flight.done.set()

    def _fetch(self, provider: Provider[Any], key: str, query: TrackQuery) -> Result[Any]:
        try:
            result = provider.fetch(query, self.http(provider.name, provider.min_interval))
        except Exception as error:
            return self._failed(provider, error)
        if not isinstance(result, TryLater):
            try:
                self._cache.put(provider.name, key, result, provider.kind)
            except Exception as error:  # the answer is still good
                log.warning("provider %s: not cached (%s)", provider.name, type(error).__name__)
        return result

    def _failed(self, provider: Provider[Any], error: Exception) -> TryLater:
        # Only the type: an exception's text may hold a URL, and so the track.
        what = error.reason if isinstance(error, Unavailable) else type(error).__name__
        log.warning("provider %s: try later (%s)", provider.name, what)
        return TryLater(error.seconds if isinstance(error, Unavailable) else RETRY_SECONDS)
