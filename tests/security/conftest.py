"""A made-up Access team: its signing key, its tokens, and its certificate URL."""

import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

TEAM = "team.example.com"
AUDIENCE = "0123456789abcdef"
CERTS_URL = f"https://{TEAM}/cdn-cgi/access/certs"
EMAIL = "alex@example.com"

type MakeToken = Callable[..., str]


@pytest.fixture(scope="session")
def signing_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(scope="session")
def other_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def public_jwk(key: rsa.RSAPrivateKey, kid: str = "key-1") -> dict[str, Any]:
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    return {**jwk, "kid": kid, "alg": "RS256", "use": "sig"}


@pytest.fixture
def make_token(signing_key: rsa.RSAPrivateKey) -> MakeToken:
    def make(
        *,
        key: Any = signing_key,
        algorithm: str = "RS256",
        kid: str | None = "key-1",
        **claims: Any,
    ) -> str:
        now = int(time.time())
        payload = {
            "aud": [AUDIENCE],
            "email": EMAIL,
            "exp": now + 600,
            "iat": now,
            "nbf": now,
            "iss": f"https://{TEAM}",
            "type": "app",
            "sub": "0b0c0d0e",
            **claims,
        }
        payload = {name: value for name, value in payload.items() if value is not None}
        headers = {} if kid is None else {"kid": kid}
        return jwt.encode(payload, key, algorithm=algorithm, headers=headers)

    return make


@dataclass
class CertsServer:
    """Answers the certificate URL, and counts how often it is asked."""

    keys: list[dict[str, Any]]
    response: httpx.Response | None = None
    error: Exception | None = None
    urls: list[str] = field(default_factory=list)

    async def answer(self, request: httpx.Request) -> httpx.Response:
        self.urls.append(str(request.url))
        if self.error is not None:
            raise self.error
        return self.response or httpx.Response(200, json={"keys": self.keys, "public_certs": []})


@pytest.fixture
def certs(signing_key: rsa.RSAPrivateKey) -> CertsServer:
    return CertsServer([public_jwk(signing_key)])
