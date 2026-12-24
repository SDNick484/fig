"""Check the token that Cloudflare Access adds to every request it lets through.

https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/authorization-cookie/validating-json/
"""

import asyncio
import logging
import re
import time
from collections.abc import Callable
from typing import Any

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey

from fig.config import Settings

KEYS_MAX_AGE = 3600.0
FETCH_INTERVAL = 60.0
FETCH_TIMEOUT = 5.0
# Allowed difference between this machine's clock and Cloudflare's, in seconds.
CLOCK_LEEWAY = 30

_LABEL = r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?"
_HOST_NAME = re.compile(rf"(?:{_LABEL}\.)+(?=[a-z]){_LABEL}", re.ASCII | re.IGNORECASE)

log = logging.getLogger(__name__)


class AccessDenied(Exception):
    """The text names the check that failed, for the log. It never holds the token or the email."""


class KeysUnavailable(Exception):
    """No token can be checked, because the team's keys were never fetched."""


def check_access_settings(settings: Settings) -> None:
    """Raise ValueError unless both Access settings are usable, or neither is set."""
    domain, audience = settings.access_team_domain, settings.access_audience
    if bool(domain) != bool(audience):
        raise ValueError(
            "FIG_ACCESS_TEAM_DOMAIN and FIG_ACCESS_AUDIENCE belong together: set both, or neither"
        )
    if domain and not _HOST_NAME.fullmatch(domain):
        raise ValueError(
            "FIG_ACCESS_TEAM_DOMAIN must be a plain host name such as "
            "<team>.cloudflareaccess.com, without https:// or a path"
        )


def _team_url(team_domain: str) -> str:
    return f"https://{team_domain.lower()}"


class KeySource:
    """The team's public keys by ID, fetched when needed and kept for an hour.

    If a fetch fails, the keys from the last good one stay in use.
    """

    def __init__(
        self,
        team_domain: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.url = f"{_team_url(team_domain)}/cdn-cgi/access/certs"
        # Made once, here: reading the root certificates would hold up the event loop.
        self.tls = httpx.create_ssl_context()
        self._transport = transport
        self._clock = clock
        self._lock = asyncio.Lock()
        self._keys: dict[str, RSAPublicKey] = {}
        self._fetched_at = 0.0
        self._tried_at: float | None = None

    async def get(self, kid: str) -> RSAPublicKey | None:
        """The key with this ID, or None. Raises KeysUnavailable if there were never any keys."""
        known = kid in self._keys
        # While another request replaces old keys, a known one is still good enough.
        if self._should_fetch(kid) and not (known and self._lock.locked()):
            async with self._lock:
                if self._should_fetch(kid):  # unless the request before this one just did
                    await self._fetch()
        if not self._keys:
            raise KeysUnavailable
        return self._keys.get(kid)

    def _should_fetch(self, kid: str) -> bool:
        now = self._clock()
        if self._tried_at is not None and now - self._tried_at < FETCH_INTERVAL:
            return False
        return kid not in self._keys or now - self._fetched_at >= KEYS_MAX_AGE

    async def _fetch(self) -> None:
        try:
            async with (
                asyncio.timeout(2 * FETCH_TIMEOUT),
                httpx.AsyncClient(
                    verify=self.tls,
                    transport=self._transport,
                    timeout=FETCH_TIMEOUT,
                    follow_redirects=False,
                ) as client,
            ):
                response = await client.get(self.url)
            if response.status_code != 200:
                raise ValueError(f"status {response.status_code}")
            keys = _read_keys(response.json())
            if not keys:
                raise ValueError("no usable keys")
        except (httpx.HTTPError, TimeoutError, ValueError) as error:
            log.warning("Could not fetch the Access keys: %s: %s", type(error).__name__, error)
        else:
            self._keys = keys
            self._fetched_at = self._clock()
        finally:
            # Set at the end, so that requests arriving meanwhile wait for the result.
            self._tried_at = self._clock()


def _read_keys(document: Any) -> dict[str, RSAPublicKey]:
    """The RS256 signing keys in a JWK set. Anything else in it is left out."""
    entries = document.get("keys") if isinstance(document, dict) else None
    keys = {}
    for entry in entries if isinstance(entries, list) else []:
        if (
            not isinstance(entry, dict)
            or not isinstance(entry.get("kid"), str)
            or entry.get("kty") != "RSA"
            or entry.get("alg", "RS256") != "RS256"
            or entry.get("use", "sig") != "sig"
        ):
            continue
        try:
            key = jwt.PyJWK(entry, algorithm="RS256").key
        except jwt.PyJWTError:
            continue
        if isinstance(key, RSAPublicKey):
            keys[entry["kid"]] = key
    return keys


async def verify_access_token(token: str, settings: Settings, keys: KeySource) -> str:
    """Return the email in a valid token. Raises AccessDenied, or KeysUnavailable."""
    if not settings.access_team_domain or not settings.access_audience:
        raise AccessDenied("the Access settings are missing")
    try:
        header = jwt.get_unverified_header(token)
    except (jwt.PyJWTError, ValueError) as error:
        raise AccessDenied(f"token header: {type(error).__name__}") from None
    # Only a reason to stop early. Below, the algorithm is fixed whatever the token says.
    if header.get("alg") != "RS256":
        raise AccessDenied("the token's algorithm is not RS256")
    kid = header.get("kid")
    key = await keys.get(kid) if isinstance(kid, str) else None
    if key is None:
        raise AccessDenied("the token's key ID is missing or unknown")
    try:
        claims = jwt.decode(
            token,
            key,
            algorithms=["RS256"],
            audience=settings.access_audience,
            issuer=_team_url(settings.access_team_domain),
            leeway=CLOCK_LEEWAY,
            options={"require": ["aud", "exp", "iat", "iss"]},
        )
    except (jwt.PyJWTError, ValueError) as error:
        raise AccessDenied(f"token: {type(error).__name__}") from None
    email = claims.get("email")
    if not isinstance(email, str) or not email.strip():
        raise AccessDenied("the token has no email, as with a service token")
    return email
