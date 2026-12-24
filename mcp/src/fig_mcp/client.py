"""JSON over HTTP to fig.

Blocking, and only the standard library. The tools call it in a worker thread. It never
follows a redirect, uses a proxy, or repeats a request, so the secret goes to fig alone and
a change is sent once.

Nothing here puts fig's address, the secret, or an email in an error or a log line.
"""

from __future__ import annotations

import http.client
import json
import logging
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping
from typing import Any

from . import __version__

log = logging.getLogger(__name__)

SHORTEST_SECRET = 32  # fig's own limit
TIMEOUT = 15.0  # seconds without a byte from fig
HEALTH_TIMEOUT = 3.0
MAX_BODY = 5_000_000  # bytes. The ids of a smart playlist that finds a whole library fit many times
NOT_ANSWERING = "fig is not answering right now. Try again in a minute."
# What a header can carry, without spaces: `openssl rand -hex 32` is all of this.
_SECRET = re.compile(r"[!-~]+")


class FigError(Exception):
    """`message` is for the listener. `status` is fig's HTTP status, or None if no usable answer came."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.status = status


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def check_url(url: str) -> str:
    """fig's address without a slash at the end. Raises ValueError, which does not repeat it."""
    problem = "FIG_URL must be fig's address, such as http://fig:8080, with no path and no password in it"
    try:
        parts = urllib.parse.urlsplit(url)
        _ = parts.port  # raises for a port that is not a number
    except ValueError:
        raise ValueError(problem) from None
    if (
        parts.scheme not in ("http", "https")
        or not parts.hostname
        or "@" in parts.netloc
        or parts.path not in ("", "/")
        or parts.query
        or parts.fragment
        or re.search(r"[\s\x00-\x1f]", url)
    ):
        raise ValueError(problem)
    return f"{parts.scheme}://{parts.netloc}"


def check_secret(secret: str) -> str:
    """The secret, if fig would take it. Raises ValueError, which does not repeat it."""
    if len(secret) < SHORTEST_SECRET or not _SECRET.fullmatch(secret):
        raise ValueError(
            f"FIG_MCP_SECRET must have {SHORTEST_SECRET} characters or more, and only letters, digits, and "
            "punctuation. It is the same value as in fig's own settings"
        )
    return secret


class FigClient:
    def __init__(self, url: str, secret: str, *, timeout: float = TIMEOUT) -> None:
        self._url = check_url(url)
        self._secret = check_secret(secret)
        self._timeout = timeout
        self._opener = urllib.request.build_opener(_NoRedirect, urllib.request.ProxyHandler({}))

    def profile_id(self, email: str) -> int | None:
        """The profile that has this email, or None. The only request that carries the secret."""
        try:
            answer = self._send("POST", "/api/mcp/profile", {"email": email}, {"X-Fig-Mcp-Secret": self._secret})
        except FigError as error:
            if error.status == 404:
                log.info("fig knows no profile for this sign-in, or FIG_MCP_SECRET is not in fig's own settings")
                return None
            if error.status == 400:  # what fig answers to a Host header that it does not know
                log.error("fig refused the request. Its FIG_ALLOWED_HOSTS must include the host name in FIG_URL")
                raise FigError(
                    "fig refused the request of its MCP service. Whoever runs fig should add the host name in FIG_URL "
                    "to FIG_ALLOWED_HOSTS.",
                    400,
                ) from None
            if error.status == 403:
                log.error("fig refused FIG_MCP_SECRET. It must be the same in fig and in this service")
                raise FigError(
                    "fig does not accept its MCP service. Whoever runs fig can find the reason in the service's log.",
                    403,
                ) from None
            raise
        found = answer.get("profileId") if isinstance(answer, dict) else None
        if isinstance(found, bool) or not isinstance(found, int):
            raise FigError("fig sent an answer that this service does not understand.")
        return found

    def get(self, profile_id: int, path: str, params: Mapping[str, object] | None = None) -> Any:
        query = {key: value for key, value in (params or {}).items() if value is not None}
        if query:
            path = f"{path}?{urllib.parse.urlencode(query)}"
        return self._send("GET", path, None, {"X-Fig-Profile": str(profile_id)})

    def post(self, profile_id: int, path: str, body: Mapping[str, object]) -> Any:
        return self._send("POST", path, body, {"X-Fig-Profile": str(profile_id)})

    def healthy(self) -> bool:
        try:
            self._send("GET", "/api/health", None, {}, timeout=HEALTH_TIMEOUT)
        except FigError:
            return False
        return True

    def _send(
        self,
        method: str,
        path: str,
        body: Mapping[str, object] | None,
        headers: Mapping[str, str],
        *,
        timeout: float | None = None,
    ) -> Any:
        sent = {
            "Accept": "application/json",
            "User-Agent": f"fig-mcp/{__version__}",
            "X-Requested-With": "XMLHttpRequest",  # fig refuses a change without it
            **headers,
        }
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            sent["Content-Type"] = "application/json"
        request = urllib.request.Request(self._url + path, data=data, headers=sent, method=method)
        what = f"{method} {path.partition('?')[0]}"
        try:
            with self._opener.open(request, timeout=timeout or self._timeout) as response:
                raw = response.read(MAX_BODY + 1)
        except urllib.error.HTTPError as error:
            log.warning("%s: fig answered %s", what, error.code)
            with error:
                raise FigError(_message(error), error.code) from None
        except (OSError, http.client.HTTPException) as error:  # URLError and timeouts are OSErrors
            log.warning("%s: no answer from fig (%s)", what, type(error).__name__)
            raise FigError(NOT_ANSWERING) from None
        if len(raw) > MAX_BODY:
            raise FigError("fig sent more than this service accepts.")
        try:
            return json.loads(raw)
        except ValueError:
            log.warning("%s: fig's answer is not JSON", what)
            raise FigError("fig sent an answer that this service does not understand.") from None


def _message(error: urllib.error.HTTPError) -> str:
    """fig's own words for a request it refused, and otherwise a general sentence."""
    if error.code in (400, 404, 409):
        try:
            answer = json.loads(error.read(10_000))
            message, term = answer["error"]["message"], answer.get("term")
        except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError):
            message = term = None
        if isinstance(message, str) and message.strip():
            rule = f"Rule {term + 1}: " if isinstance(term, int) else ""  # fig counts from 0
            return f"{rule}{message.strip()[:300]}"
    return "fig could not answer that. Its log may say why."
