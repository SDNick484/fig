import asyncio
import ssl
import time
from dataclasses import replace

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa

from fig.config import Settings
from fig.security.access import (
    AccessDenied,
    KeySource,
    KeysUnavailable,
    check_access_settings,
    verify_access_token,
)
from tests.security.conftest import (
    AUDIENCE,
    CERTS_URL,
    EMAIL,
    TEAM,
    CertsServer,
    MakeToken,
    public_jwk,
)

HOUR = 3600


class Clock:
    now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def keys(certs: CertsServer, clock: Clock) -> KeySource:
    return KeySource(TEAM, transport=httpx.MockTransport(certs.answer), clock=clock)


@pytest.fixture
def access(settings: Settings) -> Settings:
    return replace(settings, access_team_domain=TEAM, access_audience=AUDIENCE)


def verify(token: str, settings: Settings, keys: KeySource) -> str:
    return asyncio.run(verify_access_token(token, settings, keys))


def has(keys: KeySource, kid: str) -> bool:
    return asyncio.run(keys.get(kid)) is not None


def test_a_valid_token_gives_the_email(
    access: Settings, keys: KeySource, make_token: MakeToken, certs: CertsServer
) -> None:
    assert verify(make_token(), access, keys) == EMAIL
    assert verify(make_token(aud=["another", AUDIENCE]), access, keys) == EMAIL
    assert certs.urls == [CERTS_URL]


def test_the_team_domain_may_be_in_any_case(
    access: Settings, certs: CertsServer, make_token: MakeToken
) -> None:
    keys = KeySource("Team.Example.COM", transport=httpx.MockTransport(certs.answer))
    settings = replace(access, access_team_domain="Team.Example.COM")
    assert verify(make_token(), settings, keys) == EMAIL


@pytest.mark.parametrize(
    ("claims", "check"),
    [
        ({"exp": 1}, "ExpiredSignature"),
        ({"exp": None}, "MissingRequiredClaim"),
        ({"iat": None}, "MissingRequiredClaim"),
        ({"nbf": 99999999999}, "ImmatureSignature"),
        ({"aud": ["another"]}, "InvalidAudience"),
        ({"aud": []}, "MissingRequiredClaim"),
        ({"aud": None}, "MissingRequiredClaim"),
        ({"iss": "https://other.example.com"}, "InvalidIssuer"),
        ({"iss": f"https://{TEAM}/"}, "InvalidIssuer"),
        ({"iss": None}, "MissingRequiredClaim"),
        # A service token has no email, and an empty subject.
        ({"email": None, "sub": "", "common_name": "client"}, "email"),
        ({"email": " "}, "email"),
        ({"email": [EMAIL]}, "email"),
    ],
)
def test_refused_claims(
    access: Settings, keys: KeySource, make_token: MakeToken, claims: dict[str, object], check: str
) -> None:
    with pytest.raises(AccessDenied, match=check):
        verify(make_token(**claims), access, keys)


def test_a_small_clock_difference_is_accepted(
    access: Settings, keys: KeySource, make_token: MakeToken
) -> None:
    soon = int(time.time()) + 10
    assert verify(make_token(iat=soon, nbf=soon), access, keys) == EMAIL


def test_wrong_key(
    access: Settings, keys: KeySource, make_token: MakeToken, other_key: rsa.RSAPrivateKey
) -> None:
    with pytest.raises(AccessDenied, match="InvalidSignature"):
        verify(make_token(key=other_key), access, keys)


def test_only_rs256(
    access: Settings,
    keys: KeySource,
    make_token: MakeToken,
    certs: CertsServer,
    signing_key: rsa.RSAPrivateKey,
) -> None:
    public_pem = signing_key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    hmac = jwt.algorithms.HMACAlgorithm(jwt.algorithms.HMACAlgorithm.SHA256)
    signed, _ = make_token(key="k" * 32, algorithm="HS256").rsplit(".", 1)
    forged = jwt.utils.base64url_encode(hmac.sign(signed.encode(), public_pem)).decode()
    tokens = [
        make_token(key=None, algorithm="none"),
        make_token(algorithm="RS512"),
        make_token(algorithm="PS256"),
        make_token(key=ec.generate_private_key(ec.SECP256R1()), algorithm="ES256"),
        f"{signed}.{forged}",
    ]
    for token in tokens:
        with pytest.raises(AccessDenied, match="algorithm"):
            verify(token, access, keys)
    assert certs.urls == []  # refused before looking for a key


@pytest.mark.parametrize("token", ["", "x", "a.b.c", "..", "\xff\xfe.\xe9.\xe9", "e30.e30.e30"])
def test_garbage(access: Settings, keys: KeySource, token: str) -> None:
    with pytest.raises(AccessDenied):
        verify(token, access, keys)


def test_a_key_id_is_needed(access: Settings, keys: KeySource, make_token: MakeToken) -> None:
    with pytest.raises(AccessDenied, match="key ID"):
        verify(make_token(kid=None), access, keys)
    with pytest.raises(AccessDenied, match="key ID"):
        verify(make_token(kid="unknown"), access, keys)


def test_missing_settings(settings: Settings, keys: KeySource, make_token: MakeToken) -> None:
    with pytest.raises(AccessDenied, match="settings"):
        verify(make_token(), settings, keys)


def test_a_refusal_never_holds_the_token_or_the_email(
    access: Settings, keys: KeySource, make_token: MakeToken
) -> None:
    token = make_token(aud=["another"])
    with pytest.raises(AccessDenied) as caught:
        verify(token, access, keys)
    assert token not in str(caught.value)
    assert EMAIL not in str(caught.value)


def test_keys_are_cached_for_an_hour(keys: KeySource, certs: CertsServer, clock: Clock) -> None:
    assert has(keys, "key-1")
    clock.now += HOUR - 1
    assert has(keys, "key-1")
    assert len(certs.urls) == 1
    clock.now += 1
    assert has(keys, "key-1")
    assert len(certs.urls) == 2


def test_a_withdrawn_key_is_forgotten(
    keys: KeySource, certs: CertsServer, clock: Clock, other_key: rsa.RSAPrivateKey
) -> None:
    assert has(keys, "key-1")
    certs.keys = [public_jwk(other_key, "key-2")]
    clock.now += HOUR
    assert not has(keys, "key-1")
    assert has(keys, "key-2")


def test_an_unknown_key_is_looked_up_once_a_minute(
    keys: KeySource, certs: CertsServer, clock: Clock, other_key: rsa.RSAPrivateKey
) -> None:
    assert has(keys, "key-1")
    certs.keys.append(public_jwk(other_key, "key-2"))
    clock.now += 59
    assert not has(keys, "key-2")
    assert len(certs.urls) == 1
    clock.now += 1
    assert has(keys, "key-2")
    assert not has(keys, "key-3")
    assert len(certs.urls) == 2


BROKEN = [
    httpx.ConnectError("unreachable"),
    httpx.ReadTimeout("slow"),
    httpx.Response(500),
    httpx.Response(302, headers={"Location": "https://other.example.com/"}),
    httpx.Response(200, text="<html>"),
    httpx.Response(200, json=[]),
    httpx.Response(200, json={"keys": None}),
    httpx.Response(200, json={"keys": [None, {}, {"kty": "RSA", "kid": "key-1", "n": "", "e": 1}]}),
]


@pytest.mark.parametrize("failure", BROKEN, ids=str)
def test_old_keys_are_used_while_the_url_fails(
    keys: KeySource, certs: CertsServer, clock: Clock, failure: httpx.Response | Exception
) -> None:
    assert has(keys, "key-1")
    if isinstance(failure, Exception):
        certs.error = failure
    else:
        certs.response = failure
    clock.now += 5 * HOUR
    assert has(keys, "key-1")
    assert has(keys, "key-1")
    assert not has(keys, "key-2")
    assert certs.urls == [CERTS_URL] * 2  # not followed, and not asked again within the minute


@pytest.mark.parametrize("failure", BROKEN, ids=str)
def test_no_keys_at_all(
    keys: KeySource, certs: CertsServer, clock: Clock, failure: httpx.Response | Exception
) -> None:
    if isinstance(failure, Exception):
        certs.error = failure
    else:
        certs.response = failure
    for _ in range(2):
        with pytest.raises(KeysUnavailable):
            has(keys, "key-1")
    assert len(certs.urls) == 1
    certs.error = certs.response = None
    clock.now += 60
    assert has(keys, "key-1")


def test_only_rsa_signing_keys_are_kept(
    keys: KeySource, certs: CertsServer, signing_key: rsa.RSAPrivateKey
) -> None:
    good = certs.keys[0]
    certs.keys += [
        {"kty": "oct", "kid": "shared", "k": "c2VjcmV0", "alg": "HS256"},
        {**good, "kid": "other-algorithm", "alg": "RS512"},
        {**good, "kid": "encryption", "use": "enc"},
        {**good, "kid": 7},
    ]
    assert has(keys, "key-1")
    assert not any(has(keys, kid) for kid in ("shared", "other-algorithm", "encryption"))


def test_requests_at_the_same_time_share_one_fetch(certs: CertsServer, clock: Clock) -> None:
    async def run() -> None:
        release = asyncio.Event()

        async def slow(request: httpx.Request) -> httpx.Response:
            await release.wait()
            return await certs.answer(request)

        keys = KeySource(TEAM, transport=httpx.MockTransport(slow), clock=clock)
        first = [asyncio.create_task(keys.get("key-1")) for _ in range(5)]
        await asyncio.sleep(0.01)  # the event loop is free while the keys are on their way
        release.set()
        assert None not in await asyncio.gather(*first)
        assert len(certs.urls) == 1

        # An hour later, only the request that fetches waits. The others use the old key.
        release.clear()
        clock.now += HOUR
        refresh = asyncio.create_task(keys.get("key-1"))
        await asyncio.sleep(0.01)
        assert await asyncio.wait_for(keys.get("key-1"), 1) is not None
        assert not refresh.done()
        release.set()
        assert await refresh is not None
        assert len(certs.urls) == 2

    asyncio.run(run())


def test_the_fetch_checks_certificates(keys: KeySource) -> None:
    assert keys.tls.verify_mode is ssl.CERT_REQUIRED
    assert keys.tls.check_hostname


@pytest.mark.parametrize(
    ("domain", "audience"), [(TEAM, None), (None, AUDIENCE), (TEAM, ""), ("", AUDIENCE)]
)
def test_half_configured(settings: Settings, domain: str | None, audience: str | None) -> None:
    with pytest.raises(ValueError, match=r"FIG_ACCESS_TEAM_DOMAIN and FIG_ACCESS_AUDIENCE"):
        check_access_settings(
            replace(settings, access_team_domain=domain, access_audience=audience)
        )


@pytest.mark.parametrize(
    "domain",
    [
        f"https://{TEAM}",
        f"{TEAM}/",
        f"{TEAM}:443",
        f"alex@{TEAM}",
        f"{TEAM}\n",
        f" {TEAM}",
        f"{TEAM}?x=",
        f"{TEAM}.",
        "team",
        "-team.example.com",
        "team..example.com",
        "192.0.2.1",
        "[::1]",
        "t\u00e9am.example.com",
        "team.example.\u212aom",  # a Kelvin sign, which lowers to k
    ],
)
def test_a_team_domain_that_is_not_a_host_name(settings: Settings, domain: str) -> None:
    with pytest.raises(ValueError, match="FIG_ACCESS_TEAM_DOMAIN"):
        check_access_settings(
            replace(settings, access_team_domain=domain, access_audience=AUDIENCE)
        )


def test_good_settings(settings: Settings, access: Settings) -> None:
    check_access_settings(settings)
    check_access_settings(access)
