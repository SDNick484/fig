"""Decide which requests reach the app, and add the security headers to every response.

Plain ASGI, so streams and disconnects pass straight through.
"""

import ipaddress
import logging
import re
from typing import NoReturn

from fastapi import FastAPI
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from fig.config import Settings
from fig.errors import ApiError, error_response
from fig.security.access import (
    AccessDenied,
    KeySource,
    KeysUnavailable,
    check_access_settings,
    verify_access_token,
)

SECURITY_HEADERS = {
    "Content-Security-Policy": "; ".join(
        [
            "default-src 'self'",
            "script-src 'self'",
            "style-src 'self'",
            "img-src 'self'",
            "connect-src 'self'",
            "media-src 'self' blob:",
            "object-src 'none'",
            "base-uri 'none'",
            "form-action 'self'",
            "frame-ancestors 'none'",
        ]
    ),
    "X-Content-Type-Options": "nosniff",
    # The wiki tab links to other sites, which need not know where the app lives.
    "Referrer-Policy": "no-referrer",
}

# Cloudflare adds headers with these names to what comes through a tunnel. One is enough.
TUNNEL_PREFIXES = (b"cf-", b"cdn-loop")
SAFE_METHODS = ("GET", "HEAD", "OPTIONS")

_HOST = re.compile(r"(\[[0-9a-f:.]+\]|[a-z0-9._-]+)(?::[0-9]*)?", re.ASCII | re.IGNORECASE)

log = logging.getLogger(__name__)


def install_security(app: FastAPI, settings: Settings) -> None:
    """Raises ValueError if the settings cannot work, so the server does not start."""
    check_access_settings(settings)
    hosts = frozenset(_allowed_host(entry) for entry in settings.allowed_hosts)
    keys = KeySource(settings.access_team_domain) if settings.access_team_domain else None
    app.add_middleware(SecurityMiddleware, settings=settings, hosts=hosts, keys=keys)


def _host_name(value: str) -> str | None:
    """The host in a Host header, in lower case and without the port. None if malformed."""
    match = _HOST.fullmatch(value)
    if match is None:
        return None
    host = match[1].lower()
    if not host.startswith("["):
        return host
    try:
        return f"[{ipaddress.IPv6Address(host[1:-1])}]"
    except ValueError:
        return None


def _allowed_host(entry: str) -> str:
    host = _host_name(entry) or _host_name(f"[{entry}]")  # an IPv6 address needs no brackets
    if host is None:
        raise ValueError(f"FIG_ALLOWED_HOSTS: {entry!r} is not a host name or an IP address")
    return host


def _is_loopback(address: str) -> bool:
    try:
        return ipaddress.ip_address(address).is_loopback
    except ValueError:
        return False


def _is_own_health_check(scope: Scope) -> bool:
    """The container asks itself by address, which need not be an allowed host."""
    return (
        scope["method"] == "GET"
        and scope["path"] == "/api/health"
        and scope.get("client") is not None
        and _is_loopback(scope["client"][0])
    )


class SecurityMiddleware:
    def __init__(
        self, app: ASGIApp, *, settings: Settings, hosts: frozenset[str], keys: KeySource | None
    ) -> None:
        self.app = app
        self.settings = settings
        self.hosts = hosts
        self.keys = keys

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self.app(scope, receive, send)
            return
        if scope["type"] != "http":  # the app has no websockets
            await send({"type": "websocket.close", "code": 1008, "reason": ""})
            return

        started = False

        async def send_with_headers(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                message.setdefault("headers", [])
                MutableHeaders(scope=message).update(SECURITY_HEADERS)
            await send(message)

        try:
            via_tunnel, email = await self._admit(scope)
        except ApiError as refusal:
            response = error_response(refusal.status, refusal.code, refusal.message)
            await response(scope, receive, send_with_headers)
            return
        scope.setdefault("state", {}).update(via_tunnel=via_tunnel, access_email=email)

        try:
            await self.app(scope, receive, send_with_headers)
        except Exception:
            # Starlette answers these outside all middleware, so without the headers. It still
            # gets the error, and logs it, but sends nothing once a response has started.
            if not started:
                response = error_response(500, "internal", "Something went wrong on the server")
                await response(scope, receive, send_with_headers)
            raise

    async def _admit(self, scope: Scope) -> tuple[bool, str | None]:
        """Whether the request came through the tunnel, and whose it is. Raises ApiError."""
        headers = [(name.lower(), value.decode("latin-1")) for name, value in scope["headers"]]

        def values(wanted: bytes) -> list[str]:
            return [value for name, value in headers if name == wanted]

        def refuse(status: int, code: str, check: str) -> NoReturn:
            # The answer is the same whichever check failed. Only the log tells.
            log.warning("Refused %r %r: %s", scope["method"], scope["path"], check)
            message = "This request is not allowed"
            if status == 503:
                message = "Sign-in cannot be checked right now. Try again in a minute"
            raise ApiError(status, code, message)

        host = values(b"host")
        if (len(host) != 1 or _host_name(host[0]) not in self.hosts) and not (
            _is_own_health_check(scope)
        ):
            refuse(400, "bad_request", "the Host header is not one of FIG_ALLOWED_HOSTS")

        via_tunnel = any(name.startswith(TUNNEL_PREFIXES) for name, _ in headers)
        email = None
        if via_tunnel:
            tokens = values(b"cf-access-jwt-assertion")
            try:
                if self.keys is None:
                    raise AccessDenied("a tunnel request, but the Access settings are missing")
                if len(tokens) != 1:
                    raise AccessDenied(f"a tunnel request with {len(tokens)} Access tokens")
                email = await verify_access_token(tokens[0], self.settings, self.keys)
            except AccessDenied as denied:
                refuse(403, "forbidden", str(denied))
            except KeysUnavailable:
                refuse(503, "unavailable", "the Access keys were never fetched")

        if scope["method"] not in SAFE_METHODS and (
            values(b"x-requested-with") != ["XMLHttpRequest"]
        ):
            refuse(403, "forbidden", "a change without X-Requested-With: XMLHttpRequest")
        return via_tunnel, email
