"""The fetcher against made-up stations on the loopback."""

import asyncio
import contextlib
import datetime
import logging
import re
import socket
import ssl
import threading
import time
import traceback
from collections.abc import Awaitable, Callable, Coroutine
from pathlib import Path
from typing import Any

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import FastAPI

from fig import __version__
from fig.radio import fetch
from fig.radio.fetch import Fetcher, Opened, Refused
from tests.radio.station import (
    ADTS,
    MP3,
    OGG,
    PUBLIC_ADDRESS,
    Handler,
    Net,
    answer,
    redirect,
    with_names,
)

URL = "http://radio.example.com/live"
STATION = answer(MP3 * 10)
M3U = "audio/x-mpegurl"
PLS = "audio/x-scpls"


def run[T](test: Callable[[Net], Coroutine[Any, Any, T]]) -> T:
    async def main() -> T:
        async with asyncio.timeout(20), Net() as net:
            return await test(net)

    return asyncio.run(main())


async def refusal(net: Net, address: str = URL) -> str:
    with pytest.raises(Refused) as caught:
        async with await net.fetcher.open(address):
            pass
    return caught.value.reason


def refused(reply: bytes | Handler, stays: bool = True) -> str:
    """The reason to refuse a station that answers this."""

    async def test(net: Net) -> str:
        await net.station("radio.example.com", reply, stays=stays)
        return await refusal(net)

    return run(test)


def opened[T](reply: bytes | Handler, look: Callable[[Opened], T], stays: bool = True) -> T:
    async def test(net: Net) -> T:
        await net.station("radio.example.com", reply, stays=stays)
        async with await net.fetcher.open(URL) as station:
            return look(station)

    return run(test)


async def read(station: Opened, size: int) -> bytes:
    data = b""
    async for chunk in station.chunks():
        assert chunk
        data += chunk
        if len(data) >= size:
            break
    return data


def heard(reply: bytes | Handler, size: int, stays: bool = True) -> bytes:
    async def test(net: Net) -> bytes:
        await net.station("radio.example.com", reply, stays=stays)
        async with await net.fetcher.open(URL) as station:
            return await read(station, size)

    return run(test)


def in_pieces(data: bytes, size: int, wait: float = 0.0) -> Handler:
    async def reply(writer: asyncio.StreamWriter) -> None:
        for at in range(0, len(data), size):
            writer.write(data[at : at + size])
            await writer.drain()
            await asyncio.sleep(wait)

    return reply


# Addresses


@pytest.mark.parametrize(
    "address",
    [
        "",
        "radio.example.com",
        "//radio.example.com/",
        "ftp://radio.example.com/",
        "file:///etc/passwd",
        "icy://radio.example.com/",
        "http:///live",
        "http://alex@radio.example.com/",
        "http://alex:word@radio.example.com/",
        "http://:word@radio.example.com/",
        "http://radio.example.com:0/",
        "http://radio.example.com:65536/",
        "http://radio.example.com:eighty/",
        "http://radio..example.com/",
        "http://.example.com/",
        "http://radio.example.com../",
        "http://radio%2eexample.com/",
        "http://radio example.com/",
        "http://radio.example.com/a\r\nX-Header: b",
        "http://[::1/",
        "http://[2606:4700:4700::1111%eth0]/",
        "http://[2606:4700:4700::1111%25eth0]/",
        f"http://{'a' * 64}.example.com/",
        "http://①②⑦.0.0.1/",
        "http://radio.example.com/" + "a" * 2000,
        "http://radio.example.com/" + "ä" * 700,  # 2,000 only when it is written out
    ],
)
def test_other_addresses_are_refused_before_a_lookup(address: str) -> None:
    async def test(net: Net) -> None:
        assert await refusal(net, address) == "not_allowed"
        assert net.asked == net.connected == []

    run(test)


@pytest.mark.parametrize(
    "host",
    [
        "127.0.0.1",
        "127.0.0.1.",
        "127.1",
        "2130706433",
        "0x7f000001",
        "0x7f.1",
        "0177.0.0.1",
        "127.0.0.1",
        "0",
        "0.0.0.0",
        "169.254.169.254",
        "100.64.0.1",
        "3232235777",  # 192.168/16
        "0xa000001",  # 10/8
        "0xac100001",  # 172.16/12
        "[::1]",
        "[::]",
        "[::ffff:127.0.0.1]",
        "[::ffff:c0a8:101]",
        "[::ffff:0:c0a8:101]",
        "[::127.0.0.1]",
        "[::c0a8:101]",
        "[64:ff9b::7f00:1]",
        "[64:ff9b::c0a8:101]",
        "[64:ff9b:1::c0a8:101]",
        "[2002:c0a8:101::1]",
        "[fe80::1]",
        "[fe80::1%25eth0]",
        "[fec0::1]",
        "[fd00::1]",
        "[ff02::1]",
    ],
)
def test_private_addresses_in_every_spelling(host: str) -> None:
    async def test(net: Net) -> None:
        assert await refusal(net, f"http://{host}/") == "not_allowed"
        assert await refusal(net, f"https://{host}:8443/") == "not_allowed"
        assert net.connected == []

    run(test)


@pytest.mark.parametrize("private", ["127.0.0.1", "fe80::1%eth0", "::ffff:127.0.0.1", "nonsense"])
def test_one_private_address_among_public_ones(private: str) -> None:
    async def test(net: Net) -> None:
        await net.station("radio.example.com", STATION)
        for found in ([PUBLIC_ADDRESS, private], [private, PUBLIC_ADDRESS]):
            net.addresses["radio.example.com"] = found
            assert await refusal(net) == "not_allowed"
        assert net.connected == []

    run(test)


def test_a_name_that_changes_after_the_check() -> None:
    """Every lookup is checked, and there is one lookup for each connection."""

    async def test(net: Net) -> None:
        await net.station("radio.example.com", redirect(URL))
        found = [[PUBLIC_ADDRESS], ["127.0.0.1"]]
        net.fetcher = Fetcher(resolve=lambda name, port: found.pop(0), connect=net.connect)
        assert await refusal(net) == "not_allowed"
        assert net.connected == [(PUBLIC_ADDRESS, 80)]
        assert found == []

    run(test)


def test_the_next_address_when_one_does_not_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fetch, "CONNECT_SECONDS", 0.05)

    async def test(net: Net) -> None:
        await net.station("radio.example.com", STATION)

        async def connect(address: str, port: int) -> socket.socket:
            if address == "8.8.4.4":
                await asyncio.sleep(60)
            return await net.connect(address, port)

        net.fetcher = Fetcher(resolve=net.resolve, connect=connect)
        net.addresses["radio.example.com"] = ["8.8.8.8", "8.8.4.4", PUBLIC_ADDRESS]
        async with await net.fetcher.open(URL):
            pass
        assert net.connected == [("8.8.8.8", 80), (PUBLIC_ADDRESS, 80)]
        dead = ["8.8.8.8", "8.8.8.8", "9.9.9.9", "8.8.4.4"]
        net.addresses["radio.example.com"] = [*dead, PUBLIC_ADDRESS]
        assert await refusal(net) == "no_answer"

    run(test)


@pytest.mark.parametrize(
    ("address", "asked", "host", "stream"),
    [
        ("http://radio.example.com", "radio.example.com", "radio.example.com", None),
        ("HTTP://Radio.Example.com.:80/#x", "radio.example.com", "radio.example.com", None),
        ("http://räk.example.com", "xn--rk-via.example.com", "xn--rk-via.example.com", None),
        (" http://1.1.1.1/ ", "1.1.1.1", "1.1.1.1", None),
        ("http://[2606:4700:4700::1111]/", "2606:4700:4700::1111", "[2606:4700:4700::1111]", None),
    ],
)
def test_the_name_that_is_looked_up_and_sent(
    address: str, asked: str, host: str, stream: str | None
) -> None:
    async def test(net: Net) -> None:
        at = "2606:4700:4700::1111" if "[" in address else PUBLIC_ADDRESS
        await net.station(asked, STATION, address=at)
        async with await net.fetcher.open(address) as station:
            assert station.stream.rstrip("/") == f"http://{host}"
            # What is stored opens the same station again.
            async with await net.fetcher.open(station.stream) as again:
                assert again.stream == station.stream
        # A number needs no lookup.
        assert net.asked == ([] if "1111" in asked or asked == PUBLIC_ADDRESS else [asked] * 2)
        assert net.requests[0].split(b"\r\n")[1] == b"Host: " + host.encode()

    run(test)


def test_any_port() -> None:
    async def test(net: Net) -> None:
        await net.station("radio.example.com", STATION, port=8000)
        async with await net.fetcher.open("http://radio.example.com:8000/;?a=b c") as station:
            assert station.stream == "http://radio.example.com:8000/;?a=b%20c"
        assert net.connected == [(PUBLIC_ADDRESS, 8000)]

    run(test)


def test_it_sends_nothing_about_anyone(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:9")
    monkeypatch.setenv("all_proxy", "http://127.0.0.1:9")

    async def test(net: Net) -> None:
        await net.station(
            "first.example.com",
            answer(
                b"",
                None,
                "Set-Cookie: a=b",
                "Location: http://radio.example.com:8000/x?y",
                status="HTTP/1.1 302 Found",
            ),
        )
        await net.station("radio.example.com", STATION, port=8000)
        async with await net.fetcher.open("http://first.example.com/"):
            pass
        agent = f"User-Agent: fig/{__version__} (https://github.com/SDNick484/fig)".encode()
        assert net.requests == [
            b"\r\n".join([b"GET / HTTP/1.1", host, agent, b"Icy-MetaData: 1", b"", b""])
            for host in [b"Host: first.example.com"]
        ] + [
            b"\r\n".join(
                [
                    b"GET /x?y HTTP/1.1",
                    b"Host: radio.example.com:8000",
                    agent,
                    b"Icy-MetaData: 1",
                    b"",
                    b"",
                ]
            )
        ]

    run(test)


# Redirects


def test_three_redirects_and_not_four() -> None:
    async def test(net: Net) -> None:
        for number in range(1, 5):
            await net.station(
                f"{number}.example.com",
                redirect(f"http://{number - 1}.example.com/" if number > 1 else URL),
                address=f"8.8.8.{number}",
            )
        await net.station("radio.example.com", STATION)
        async with await net.fetcher.open("http://3.example.com/") as station:
            assert station.stream == "http://3.example.com/"  # as redirects may change
        assert await refusal(net, "http://4.example.com/") == "no_answer"

    run(test)


def test_redirects_in_a_circle_end() -> None:
    async def test(net: Net) -> None:
        await net.station("radio.example.com", redirect("/live"))
        assert await refusal(net) == "no_answer"
        assert len(net.requests) == 4

    run(test)


@pytest.mark.parametrize(
    "to",
    [
        "http://127.0.0.1/",
        "//127.1:631/",
        "http://[::ffff:c0a8:101]/",
        "http://inside.example.com/",
        "ftp://radio.example.com/",
        "http://alex:word@radio.example.com/",
        "http://[::1",
    ],
)
def test_a_redirect_is_checked_from_the_start(to: str) -> None:
    async def test(net: Net) -> None:
        net.addresses["inside.example.com"] = ["127.0.0.1"]
        await net.station("radio.example.com", redirect(to))
        assert await refusal(net) == "not_allowed"
        assert net.connected == [(PUBLIC_ADDRESS, 80)]

    run(test)


def test_a_redirect_without_a_place() -> None:
    assert refused(answer(b"", None, status="HTTP/1.1 302 Found")) == "no_answer"


# TLS


@pytest.fixture
def certificate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ssl.SSLContext:
    """What a server for radio.example.com uses. The fetcher trusts its maker."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "Test")])
    now = datetime.datetime.now(datetime.UTC)
    made = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("radio.example.com")]), False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), False)
        .sign(key, hashes.SHA256())
    )
    file = tmp_path / "certificate.pem"
    file.write_bytes(
        made.public_bytes(serialization.Encoding.PEM)
        + key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    trusting = fetch.tls_context()
    assert trusting.check_hostname
    assert trusting.verify_mode == ssl.CERT_REQUIRED
    trusting = ssl.create_default_context(cafile=str(file))
    monkeypatch.setattr(fetch, "tls_context", lambda: trusting)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(file)
    return context


def test_tls_is_verified_against_the_name(certificate: ssl.SSLContext) -> None:
    names: list[str | None] = []
    certificate.sni_callback = lambda _socket, name, _context: names.append(name)
    body = MP3 * 2000  # more than the buffers hold

    async def test(net: Net) -> None:
        await net.station("radio.example.com", answer(body), port=443, tls=certificate)
        net.addresses["other.example.com"] = [PUBLIC_ADDRESS]
        async with await net.fetcher.open("https://radio.example.com./") as station:
            await asyncio.sleep(0.1)
            assert await read(station, len(body)) == body
        await net.closed.wait()
        assert await refusal(net, "https://other.example.com/") == "no_answer"
        assert await refusal(net, "https://1.1.1.1/") == "no_answer"
        assert names == ["radio.example.com", "other.example.com", None]
        assert len(net.requests) == 1  # nothing was sent to the wrong one

    run(test)


def test_from_https_to_http(certificate: ssl.SSLContext) -> None:
    async def test(net: Net) -> None:
        await net.station("radio.example.com", redirect(URL), port=443, tls=certificate)
        await net.station("radio.example.com", STATION)
        async with await net.fetcher.open("https://radio.example.com/") as station:
            assert station.stream == "https://radio.example.com/"
        assert net.connected == [(PUBLIC_ADDRESS, 443), (PUBLIC_ADDRESS, 80)]

    run(test)


def test_a_certificate_that_nobody_vouches_for(certificate: ssl.SSLContext) -> None:
    async def test(net: Net) -> str:
        await net.station("radio.example.com", STATION, port=443, tls=certificate)
        fetch.tls_context = lambda: ssl.create_default_context()  # undone by the fixture
        return await refusal(net, "https://radio.example.com/")

    assert run(test) == "no_answer"


# Playlist files


@pytest.mark.parametrize(
    ("kind", "body"),
    [
        (PLS, f"[playlist]\nNumberOfEntries=1\nFile1={URL}\nTitle1=Example Jazz\n"),
        ("text/plain", f"\r\n [Playlist]\r\nfile1 = {URL}\r\n"),
        (M3U, f"#EXTM3U\n#EXTINF:-1,Example Jazz\n{URL}\n"),
        (M3U, f"\ufeff{URL}"),
        ("application/octet-stream", f"\ufeff#EXTM3U\r{URL}\r"),
        ("text/plain; charset=utf-8", f"{URL}\n"),
        ("audio/mpeg", f"#EXTM3U\n{URL}\n"),
        (None, f"#extm3u\n{URL}\n"),
        # The first one that is allowed
        (M3U, f"http://127.0.0.1/\nC:\\radio.mp3\nftp://a.example.com/\n{URL}\n"),
        (PLS, f"[playlist]\nFile1=http://inside.example.com/\nFile2={URL}\n"),
        # A line that the limit cuts off is not an address.
        (M3U, f"{URL}\n" + "#\n" * 32768),
    ],
)
def test_the_station_in_a_playlist_file(kind: str | None, body: str) -> None:
    async def test(net: Net) -> None:
        net.addresses["inside.example.com"] = [PUBLIC_ADDRESS, "127.0.0.1"]
        await net.station("list.example.com", answer(body.encode(), kind), port=81, stays=False)
        await net.station("radio.example.com", redirect("http://real.example.com:82/"))
        await net.station("real.example.com", STATION, port=82)
        async with await net.fetcher.open("http://list.example.com:81/") as station:
            assert station.stream == URL  # and not where that one redirects
        assert {address for address, _ in net.connected} == {PUBLIC_ADDRESS}

    run(test)


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        ("http://127.0.0.1/\n", "not_allowed"),
        ("http://inside.example.com/\nhttp://[::1]/", "not_allowed"),
        ("C:\\radio.mp3\n", "not_allowed"),
        ("#EXTM3U\n#EXT-X-VERSION:3\n#EXTINF:10,\n1.ts\n", "hls"),
        (f"#EXTM3U\n{URL}\n#ext-x-endlist", "hls"),
        ("#EXTM3U\n# nothing\n", "not_a_stream"),
        ("", "not_a_stream"),
        ("http://nowhere.example.com/\n", "no_answer"),
        ("#" * 65536 + f"\n{URL}\n", "not_a_stream"),
        ("http://127.0.0.1/\n" * fetch.MAX_LINES + URL, "not_allowed"),
        ("#EXTM3U\n" + "#" * (65536 - 8 - len(URL)) + "\n" + URL + "/a", "not_a_stream"),
    ],
)
def test_a_playlist_file_without_a_station(body: str, reason: str) -> None:
    async def test(net: Net) -> None:
        net.addresses["inside.example.com"] = ["127.0.0.1"]
        await net.station("list.example.com", answer(body.encode(), M3U), port=81, stays=False)
        await net.station("radio.example.com", STATION)
        assert await refusal(net, "http://list.example.com:81/") == reason
        assert net.connected == [(PUBLIC_ADDRESS, 81)]

    run(test)


@pytest.mark.parametrize("dead", ["unknown", "closed", "silent", "error", "list", "certificate"])
def test_the_next_line_when_a_station_does_not_answer(
    dead: str, monkeypatch: pytest.MonkeyPatch, certificate: ssl.SSLContext
) -> None:
    monkeypatch.setattr(fetch, "LINE_SECONDS", 0.2)

    async def test(net: Net) -> None:
        first = {
            "unknown": "http://unknown.example.com/",
            "certificate": "https://dead.example.com/",
        }.get(dead, "http://dead.example.com/")
        replies = {
            "silent": answer(),
            "error": answer(status="HTTP/1.1 503 Full"),
            "list": answer(b"http://unknown.example.com/", M3U, "Content-Length: 27"),
        }
        net.addresses["dead.example.com"] = ["8.8.8.8"]
        if dead in replies:
            await net.station("dead.example.com", replies[dead], address="8.8.8.8")
        if dead == "certificate":
            await net.station("", STATION, address="8.8.8.8", port=443, tls=certificate)
        body = f"http://127.0.0.1/\n{first}\n{URL}\n".encode()
        await net.station("list.example.com", answer(body, M3U), port=81, stays=False)
        await net.station("radio.example.com", STATION)
        async with await net.fetcher.open("http://list.example.com:81/") as station:
            assert station.stream == URL

    run(test)


@pytest.mark.parametrize(
    ("lines", "reason"),
    [
        (["dead", "dead2"], "no_answer"),
        (["inside", "dead"], "no_answer"),
        (["dead", "inside"], "no_answer"),
        (["dead", "page"], "no_answer"),  # the first one that was tried
        (["page", "radio"], "not_a_stream"),  # it did answer
        (["turns", "radio"], "not_allowed"),  # as any redirect to a private address
    ],
)
def test_the_reason_when_no_line_plays(lines: list[str], reason: str) -> None:
    async def test(net: Net) -> None:
        body = "".join(f"http://{line}.example.com/\n" for line in lines).encode()
        await net.station("list.example.com", answer(body, M3U), port=81, stays=False)
        await net.station("page.example.com", answer(HTML, "text/html"), address="8.8.8.8")
        await net.station("turns.example.com", redirect("http://127.0.0.1/"), address="8.8.4.4")
        await net.station("radio.example.com", STATION)
        net.addresses["inside.example.com"] = ["127.0.0.1"]
        net.addresses["dead.example.com"] = net.addresses["dead2.example.com"] = ["9.9.9.9"]
        assert await refusal(net, "http://list.example.com:81/") == reason

    run(test)


def test_many_dead_lines_have_one_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fetch, "OPEN_SECONDS", 0.5)
    monkeypatch.setattr(fetch, "LINE_SECONDS", 0.2)

    async def test(net: Net) -> None:
        body = "".join(f"http://radio.example.com/{number}\n" for number in range(20)).encode()
        await net.station("list.example.com", answer(body, M3U), port=81, stays=False)
        await net.station("radio.example.com", answer())
        began = time.monotonic()
        assert await refusal(net, "http://list.example.com:81/") == "no_answer"
        assert 0.4 < time.monotonic() - began < 2
        assert len(net.requests) == 4  # the list, and three lines

    run(test)


def test_the_last_line_has_the_time_that_is_left(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fetch, "LINE_SECONDS", 0.05)

    async def slowly(writer: asyncio.StreamWriter) -> None:
        await asyncio.sleep(0.3)
        writer.write(STATION)

    async def test(net: Net) -> None:
        body = f"{URL}\nftp://radio.example.com/\n{URL}\n".encode()  # no other one is left
        await net.station("list.example.com", answer(body, M3U), port=81, stays=False)
        await net.station("radio.example.com", slowly)
        async with await net.fetcher.open("http://list.example.com:81/"):
            pass

    run(test)


def test_a_playlist_file_in_a_playlist_file() -> None:
    async def test(net: Net) -> None:
        for number, to in ((3, "http://2.example.com/"), (2, "http://1.example.com/"), (1, URL)):
            await net.station(
                f"{number}.example.com",
                answer(to.encode(), M3U),
                address=f"8.8.8.{number}",
                stays=False,
            )
        await net.station("radio.example.com", STATION)
        async with await net.fetcher.open("http://2.example.com/") as station:
            assert station.stream == URL
        assert await refusal(net, "http://3.example.com/") == "not_a_stream"

    run(test)


# Limits


def test_a_large_header() -> None:
    def padded(size: int) -> bytes:
        head = answer(b"", "audio/mpeg", "X: ")
        return head[:-4] + b"a" * (size - len(head)) + b"\r\n\r\n" + MP3 * 10

    assert heard(padded(16 * 1024), 4170) == MP3 * 10
    assert refused(padded(16 * 1024 + 1)) == "no_answer"
    # All at once, in lines, without an end, and in answers before the answer
    assert refused(answer(MP3 * 10, "audio/mpeg", *["X: y"] * 4000)) == "no_answer"
    assert refused(b"HTTP/1.1 200 OK\r\nX: " + b"a" * 70_000) == "no_answer"
    assert refused(b"HTTP/1.1 103 Early\r\nX: y\r\n\r\n" * 1000 + STATION) == "no_answer"


def test_an_answer_before_the_answer() -> None:
    assert heard(b"HTTP/1.1 103 Early Hints\r\nLink: a\r\n\r\n" + STATION, 4170) == MP3 * 10


@pytest.mark.parametrize("slow", ["lookup", "connect", "silent", "head", "body", "bytes", "list"])
def test_the_whole_opening_has_one_deadline(slow: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Each step alone is under the limit, or sends a byte now and then."""
    monkeypatch.setattr(fetch, "OPEN_SECONDS", 0.4)
    go_on = threading.Event()

    async def test(net: Net) -> None:
        async def later(writer: asyncio.StreamWriter) -> None:
            await asyncio.sleep(0.25)
            writer.write(answer(URL.encode(), M3U))
            writer.write_eof()

        replies: dict[str, bytes | Handler] = {
            "silent": in_pieces(STATION, 1, 60),
            "head": in_pieces(b"HTTP/1.1 200 OK\r\nX: " + b"a" * 1000, 1, 0.05),
            "body": answer(),
            "bytes": in_pieces(answer(MP3), 80, 0.1),
            "list": later,
        }
        await net.station("radio.example.com", replies.get(slow, STATION))

        def resolve(name: str, port: int) -> list[str]:
            if slow == "lookup":
                go_on.wait(10)
            return net.resolve(name, port)

        async def connect(address: str, port: int) -> socket.socket:
            if slow == "connect":
                await asyncio.sleep(60)
            return await net.connect(address, port)

        net.fetcher = Fetcher(resolve=resolve, connect=connect)
        began = time.monotonic()
        assert await refusal(net) == "no_answer"
        assert 0.3 < time.monotonic() - began < 2

    try:
        run(test)
    finally:
        go_on.set()


def test_lookups_that_hang_do_not_pile_up(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fetch, "OPEN_SECONDS", 0.05)
    go_on, waiting = threading.Event(), list[str]()

    def resolve(name: str, port: int) -> list[str]:
        assert threading.current_thread().daemon  # so that the process can end
        waiting.append(name)
        go_on.wait(10)
        return []

    async def test(net: Net) -> None:
        net.fetcher = Fetcher(resolve=resolve, connect=net.connect)
        for _ in range(fetch.MAX_LOOKUPS + 2):
            assert await refusal(net) == "no_answer"
        assert len(waiting) == fetch.MAX_LOOKUPS
        # A number needs none.
        await net.station(PUBLIC_ADDRESS, STATION)
        async with await net.fetcher.open(f"http://{PUBLIC_ADDRESS}/"):
            pass
        for host in ("127.0.0.1", "127.1", "0x7f000001", "[::1]"):
            assert await refusal(net, f"http://{host}/") == "not_allowed"
        go_on.set()
        async with asyncio.timeout(5):
            while len(waiting) == fetch.MAX_LOOKUPS:  # until one is over
                assert await refusal(net) == "no_answer"

    try:
        run(test)
    finally:
        go_on.set()


def test_a_thread_that_cannot_start_gives_its_place_back(monkeypatch: pytest.MonkeyPatch) -> None:
    async def test(net: Net) -> None:
        await net.station("radio.example.com", STATION)

        def start(_thread: threading.Thread) -> None:
            raise RuntimeError("can't start new thread")

        with monkeypatch.context() as patch:
            patch.setattr(threading.Thread, "start", start)
            for _ in range(fetch.MAX_LOOKUPS + 1):
                assert await refusal(net) == "no_answer"
        async with await net.fetcher.open(URL):
            pass

    run(test)


def test_only_so_many_openings_at_a_time() -> None:
    most = fetch.MAX_OPENINGS

    async def test(net: Net) -> None:
        await net.station("radio.example.com", STATION)
        await net.station("silent.example.com", answer(), port=81)
        silent = "http://silent.example.com:81/"
        in_use = [await net.fetcher.open(URL) for _ in range(most + 1)]  # these do not count

        def start() -> list[asyncio.Task[Opened]]:
            return [asyncio.create_task(net.fetcher.open(silent)) for _ in range(most)]

        async def stop(tasks: list[asyncio.Task[Opened]]) -> None:
            for task in tasks:
                task.cancel()
            await asyncio.wait(tasks)

        tasks = start()
        await asyncio.sleep(0.1)
        began = time.monotonic()
        assert await refusal(net) == "no_answer"
        assert time.monotonic() - began < 1
        await stop(tasks[:1])
        in_use.append(await net.fetcher.open(URL))  # in its place
        await stop(tasks)
        for _ in range(most + 1):  # a refusal gives its place back, too
            assert await refusal(net, "http://127.0.0.1/") == "not_allowed"
        in_use.append(await net.fetcher.open(URL))
        for station in in_use:
            async with station:
                pass

    run(test)


def test_silence_ends_the_stream(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fetch, "IDLE_SECONDS", 0.3)

    async def test(net: Net) -> None:
        # Slower than the limit as a whole, but never silent for as long as that
        reply = in_pieces(answer(MP3 * 5) + b"abcde", len(answer(MP3 * 5)), 0.0)

        async def slowly(writer: asyncio.StreamWriter) -> None:
            await reply(writer)
            await in_pieces(b"fghij", 1, 0.1)(writer)

        await net.station("radio.example.com", slowly)
        async with await net.fetcher.open(URL) as station:
            data = b"".join([chunk async for chunk in station.chunks()])
        assert data == MP3 * 5 + b"abcdefghij"

    run(test)


def test_bytes_that_are_not_sound_do_not_keep_it_open(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fetch, "IDLE_SECONDS", 0.3)
    head = answer(b"", "audio/mpeg", "Transfer-Encoding: chunked")
    body = b"%x\r\n%s\r\n" % (len(MP3) * 3, MP3 * 3)

    async def drip(writer: asyncio.StreamWriter) -> None:
        writer.write(head + body + b"5;")
        await in_pieces(b"a" * 1000, 1, 0.05)(writer)

    began = time.monotonic()
    assert heard(drip, 10_000) == MP3 * 3
    assert time.monotonic() - began < 2


# The kind of sound


@pytest.mark.parametrize(
    ("kind", "body", "expected"),
    [
        ("audio/mpeg", MP3 * 2, "mp3"),
        ("Audio/MPEG; charset=x", MP3[100:] + MP3 * 2, "mp3"),
        ("audio/mp3", b"ID3" + b"\xff" * 5000 + MP3 * 2, "mp3"),
        ("audio/aac", ADTS * 2, "aac"),
        ("audio/aacp", ADTS[9:] + ADTS * 2, "aac"),
        ("application/ogg", OGG, "other"),
        ("audio/ogg", OGG, "other"),
        # The bytes decide, as stations often send a wrong type.
        ("audio/mpeg", ADTS[9:] + ADTS * 2, "aac"),
        ("audio/aacp", MP3[100:] + MP3 * 2, "mp3"),
        ("audio/ogg", MP3 * 2, "mp3"),
        ("audio/mpeg", OGG, "other"),
        ("application/octet-stream", MP3 * 2, "mp3"),
        ("application/octet-stream", ADTS * 2, "aac"),
        (None, MP3 * 2, "mp3"),
        ("", OGG, "other"),
    ],
)
def test_the_kind(kind: str | None, body: bytes, expected: str) -> None:
    assert opened(answer(body, kind), lambda station: station.kind) == expected


HTML = b"<!DOCTYPE html><html><body>A page</body></html>" * 100
JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01" + bytes(range(256)) * 300


@pytest.mark.parametrize(
    ("kind", "body"),
    [
        ("text/html", HTML),
        ("text/html", MP3 * 10),
        ("text/plain", ADTS * 10),
        ("image/jpeg", MP3 * 10),
        ("application/json", OGG),
        ("video/mpeg", MP3 * 10),
        (None, HTML),
        ("application/octet-stream", JPEG),
        ("image/jpeg", JPEG),
        ("audio/mpeg", HTML),
        ("audio/mpeg", JPEG),
        ("audio/ogg", b"x" + OGG),
        ("audio/mpeg", MP3 + ADTS),
        ("audio/mpeg", MP3 + b"x" + MP3),
        ("audio/mpeg", MP3 + MP3[:-1]),
        ("audio/mpeg", b"\xff" * 5000),
        ("audio/mpeg", b"\xff\xfb\x00\x00" * 5000),  # no fixed length
        ("video/mp4", b"\x00\x00\x00\x20ftypisom" * 100),
    ],
)
def test_what_is_not_a_stream(kind: str | None, body: bytes) -> None:
    assert refused(answer(body, kind), stays=False) == "not_a_stream"


@pytest.mark.parametrize("what", [b"\x00", b"\xff", b"\xff\xfb\x90\x00", b" "])
@pytest.mark.parametrize("kind", ["audio/mpeg", "audio/aac", "audio/ogg", M3U, "text/plain"])
def test_what_never_ends_is_given_up_after_64_kb(what: bytes, kind: str) -> None:
    sent = 0

    async def endless(writer: asyncio.StreamWriter) -> None:
        nonlocal sent
        writer.write(answer(b"", kind))
        while True:
            writer.write(what * (1024 // len(what)))
            await writer.drain()
            sent += 1024
            await asyncio.sleep(0)

    assert refused(endless) == "not_a_stream"
    assert sent < 10 * 1024 * 1024  # what the buffers of two sockets hold, and no more


def test_a_body_that_is_empty() -> None:
    assert refused(answer(b""), stays=False) == "no_answer"


def test_compressed_answers() -> None:
    body = MP3 * 10
    assert refused(answer(body, "audio/mpeg", "Content-Encoding: gzip")) == "not_a_stream"
    assert refused(answer(b"", M3U, "Content-Encoding: br")) == "not_a_stream"
    assert refused(answer(body, "audio/mpeg", "Transfer-Encoding: gzip, chunked")) == "no_answer"
    assert heard(answer(body, "audio/mpeg", "Content-Encoding: identity"), 4170) == body


@pytest.mark.parametrize("status", ["404 Not Found", "500 Oops", "401 No", "206 Part", "204 None"])
def test_other_answers(status: str) -> None:
    assert refused(answer(MP3 * 10, status=f"HTTP/1.1 {status}")) == "no_answer"


@pytest.mark.parametrize("head", [b"SSH-2.0-x\r\n\r\n", b"HTTP/2 200\r\n\r\n", b"\r\n\r\n", b""])
def test_what_is_not_http(head: bytes) -> None:
    assert refused(head + MP3 * 10, stays=False) == "no_answer"


# What is read


def test_nothing_that_was_read_ahead_is_lost() -> None:
    body = b"".join(MP3[:-2] + bytes([number, number]) for number in range(200))
    assert heard(answer(body), len(body)) == body
    assert heard(in_pieces(answer(body), 1000), len(body)) == body
    assert heard(answer(body), 10**6, stays=False) == body


def test_the_body_comes_only_once() -> None:
    async def test(net: Net) -> None:
        await net.station("radio.example.com", answer(MP3 * 2), stays=False)
        async with await net.fetcher.open(URL) as station:
            assert await read(station, 1) == MP3 * 2
            assert await read(station, 1) == b""

    run(test)


@pytest.mark.parametrize("size", [1, 7, 5000])
def test_chunked(size: int) -> None:
    body = MP3 * 4
    parts = [body[at : at + size] for at in range(0, len(body), size)] + [b""]
    coded = b"".join(b"%x;a=b\r\n%s\r\n" % (len(part), part) for part in parts)
    reply = answer(coded, "audio/mpeg", "Transfer-Encoding: chunked")
    assert heard(reply, 10**6) == body
    assert heard(in_pieces(reply, 500), 10**6) == body


def test_tiny_chunks_let_others_have_their_turn() -> None:
    async def test(net: Net) -> None:
        coded = b"".join(b"1\r\n%c\r\n" % byte for byte in MP3 * 10)
        reply = answer(coded, "audio/mpeg", "Transfer-Encoding: chunked")
        await net.station("radio.example.com", reply)
        turns = 0

        async def other() -> None:
            nonlocal turns
            while True:
                turns += 1
                await asyncio.sleep(0)

        task = asyncio.create_task(other())
        async with await net.fetcher.open(URL) as station:
            assert await read(station, len(MP3) * 10) == MP3 * 10
        task.cancel()
        assert turns > len(MP3) * 10

    run(test)


def test_a_body_with_a_length_ends_there() -> None:
    reply = answer(MP3 * 2 + b"more", "audio/mpeg", f"Content-Length: {len(MP3) * 2}")
    assert heard(reply, 10**6) == MP3 * 2
    assert heard(answer(MP3 * 2, "audio/mpeg", "Content-Length: 99999"), 10**6, False) == MP3 * 2


@pytest.mark.parametrize("size", [1, 3, 100_000])
def test_icy_instead_of_http(size: int) -> None:
    body = MP3 * 3
    reply = answer(
        body,
        None,
        "icy-notice1:<BR>This stream requires a player<BR>",
        "a line without a colon",
        "content-length",
        "icy-name:Example Jazz",
        "content-type:audio/mpeg",
        "icy-br:128",
        status="ICY 200 OK",
    )

    def look(station: Opened) -> tuple[str, str, int | None]:
        return station.kind, station.name, station.bitrate

    assert opened(in_pieces(reply, size), look) == ("mp3", "Example Jazz", 128)
    assert heard(in_pieces(reply, size), len(body)) == body
    assert heard(reply.replace(b"\r\n", b"\n"), len(body)) == body
    assert refused(answer(body, status="ICY 401 Service Unavailable")) == "no_answer"


@pytest.mark.parametrize("every", [1, 100, 417, 500, 8192])
@pytest.mark.parametrize(("sound", "kind"), [(MP3, "audio/mpeg"), (OGG, "audio/ogg")])
def test_names_among_the_first_bytes(every: int, sound: bytes, kind: str) -> None:
    # A name in every block, so that no two frames touch. At 1 they would fill the 64 KB.
    names = [b"StreamTitle='A name';"] * (40 if every == 1 else 1000)
    body = with_names(sound * 30, every, *names)

    async def test(net: Net) -> None:
        reply = answer(body, kind, f"icy-metaint: {every}")
        await net.station("radio.example.com", reply)
        async with await net.fetcher.open(URL) as station:
            assert station.metaint == every
            assert await read(station, len(body)) == body  # with the names still in it

    run(test)


def test_frames_inside_a_name_are_not_sound() -> None:
    body = with_names(b"x" * 100, 10, *[MP3 * 3] * 10)
    assert refused(answer(body, "audio/mpeg", "icy-metaint: 10"), stays=False) == "not_a_stream"


def test_names_that_are_not_announced_well() -> None:
    def metaint(station: Opened) -> int | None:
        return station.metaint

    assert opened(STATION, metaint) is None
    assert opened(answer(MP3 * 9, "audio/mpeg", "icy-metaint: 0"), metaint) is None
    for value in ("-1", "many", "1e3", "٣", "99999999999"):
        reply = answer(MP3 * 9, "audio/mpeg", f"icy-metaint: {value}")
        assert refused(reply) == "not_a_stream"


@pytest.mark.parametrize(
    ("sent", "name"),
    [
        ("Radio Süd ☂".encode(), "Radio Süd ☂"),
        ("Radio Süd €".encode("cp1252"), "Radio Süd €"),
        (b"S\x81d \xfc", "S\ufffdd ü"),  # a byte that Windows-1252 does not have
        (b"  Example\x07 \x1b[1mJazz\x7f\xc2\x85 ", "Example [1mJazz"),
        ("a\u2028b".encode(), "ab"),
        (b"<b>Jazz</b>", "<b>Jazz</b>"),
        ("ä".encode() * 300, "ä" * 255),
        # Marks that turn the direction of the text around, and one that a script needs
        ("\u202eJazz\u202c \u2066a\u2069\u200e\u200f\u061c".encode(), "Jazz a"),
        ("\u0915\u094d\u200d\u0937".encode(), "\u0915\u094d\u200d\u0937"),
        (b"", ""),
    ],
)
def test_the_name(sent: bytes, name: str) -> None:
    reply = answer(MP3 * 3, "audio/mpeg", b"icy-name: " + sent, b"icy-name: another")
    assert opened(reply, lambda station: station.name) == name


@pytest.mark.parametrize(
    ("sent", "bitrate"),
    [("128", 128), ("192,192", 192), ("0", None), ("-1", None), ("lots", None), ("9" * 50, None)],
)
def test_the_bitrate(sent: str, bitrate: int | None) -> None:
    reply = answer(MP3 * 3, "audio/mpeg", f"icy-br: {sent}")
    assert opened(reply, lambda station: station.bitrate) == bitrate
    assert opened(STATION, lambda station: (station.name, station.bitrate)) == ("", None)


# Privacy


def test_nothing_is_logged_or_told(
    caplog: pytest.LogCaptureFixture, certificate: ssl.SSLContext
) -> None:
    caplog.set_level(1)
    secret = re.compile(r"example|1\.1\.1\.1|8\.8\.8\.8|127\.0\.0\.1|jazz|secret", re.IGNORECASE)

    async def test(net: Net) -> None:
        # In debug mode, asyncio logs each connection with its addresses.
        logging.getLogger("asyncio").debug("still heard: before")
        loop = asyncio.get_running_loop()
        loop.set_debug(True)
        loop.slow_callback_duration = 10
        reply = answer(MP3 * 10, "audio/mpeg", "icy-name: Example Jazz")
        net.fetcher = Fetcher(resolve=net.resolve, connect=plain_connect(net))
        await net.station("radio.example.com", reply)
        await net.station("radio.example.com", reply, port=443, tls=certificate)
        caplog.clear()
        async with await net.fetcher.open(URL) as station:
            await read(station, 100)
            assert not secret.search(repr(station))
        async with await net.fetcher.open("https://radio.example.com/secret") as station:
            await read(station, 100)
        net.addresses["other.example.com"] = [PUBLIC_ADDRESS]
        net.addresses["dead.example.com"] = ["8.8.8.8"]
        await net.station("bad.example.com", b"secret\r\n\r\n", port=81)
        for address in (
            "https://other.example.com/",
            "http://dead.example.com/",
            "http://unknown.example.com/",
            "http://bad.example.com:81/",
            "http://127.0.0.1/secret",
            "http://alex:secret@radio.example.com/",
            "http://[secret/",
        ):
            with pytest.raises(Refused) as caught:
                await net.fetcher.open(address)
            assert str(caught.value) == caught.value.reason
            assert caught.value.__cause__ is caught.value.__context__ is None
            assert not secret.search("".join(map(str, caught.value.args)))
            assert not secret.search(traceback.format_exception_only(caught.value)[0])
        await asyncio.sleep(0.05)
        loop.set_debug(False)
        logging.getLogger("asyncio").debug("still heard: after")

    run(test)
    messages = [record.getMessage() for record in caplog.records]
    texts = [caplog.handler.format(record) for record in caplog.records]
    # The stations of this test are servers of the same loop, and log what they accept.
    ours = [text for text in texts if "got a new connection" not in text]
    assert not [text for text in ours if secret.search(text)]
    assert messages[-1] == "still heard: after"


def test_slow_callbacks_name_nobody(caplog: pytest.LogCaptureFixture) -> None:
    """In debug mode, the loop writes each slow callback down with what it was given.

    The station runs in a thread without a loop, so that every line is the fetcher's.
    """
    caplog.set_level(1)
    server = socket.create_server(("127.0.0.1", 0))
    port = server.getsockname()[1]

    def serve() -> None:
        with server, server.accept()[0] as sock:
            sock.recv(4096)
            sock.sendall(STATION)
            sock.recv(1)

    async def main() -> None:
        loop = asyncio.get_running_loop()
        loop.set_debug(True)
        loop.slow_callback_duration = 0
        fetcher = Fetcher(
            lambda name, _: ["127.0.0.2" if "inside" in name else PUBLIC_ADDRESS],
            lambda address, _: fetch.connect_to("127.0.0.1", port),
        )
        async with await fetcher.open(URL) as station:
            await read(station, 100)
        for address in (URL, "http://inside.example.com/", "http://127.0.0.1/"):  # now closed
            with pytest.raises(Refused):
                await fetcher.open(address)

    thread = threading.Thread(target=serve)
    thread.start()
    asyncio.run(main())
    thread.join()
    lines = [record.getMessage() for record in caplog.records]
    assert any(line.startswith("Executing ") for line in lines)
    secret = re.compile(rf"example\.com|1\.1\.1\.1|127\.0\.0|\b{port}\b|Jazz")
    assert [line for line in lines if secret.search(line)] == []


def plain_connect(net: Net) -> Callable[[str, int], Awaitable[socket.socket]]:
    async def connect(address: str, port: int) -> socket.socket:
        return await net.connect(address, port)

    return connect


# The end


def test_leaving_closes_the_connection() -> None:
    async def test(net: Net) -> None:
        await net.station("radio.example.com", STATION)
        async with await net.fetcher.open(URL) as station:
            chunks = station.chunks()
            assert await anext(chunks)
            assert not net.closed.is_set()
        await asyncio.wait_for(net.closed.wait(), 2)
        assert [chunk async for chunk in chunks] == []

    run(test)


@pytest.mark.parametrize("reply", [answer(HTML, "text/html"), redirect("http://127.0.0.1/")])
def test_a_refusal_closes_the_connection(reply: bytes) -> None:
    async def test(net: Net) -> None:
        await net.station("radio.example.com", reply)
        await refusal(net)
        await asyncio.wait_for(net.closed.wait(), 2)

    run(test)


@pytest.mark.parametrize("during", ["lookup", "connect", "handshake", "head", "first", "read"])
def test_cancelled(during: str) -> None:
    """The task ends at once, and no socket of it is left."""
    go_on = threading.Event()

    async def test(net: Net) -> None:
        reached = asyncio.Event()
        ended = asyncio.Event()
        loop = asyncio.get_running_loop()
        sockets: list[socket.socket] = []

        async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            await reader.read(1)
            writer.write({"first": answer(MP3), "read": STATION}.get(during, b""))
            reached.set()
            with contextlib.suppress(OSError):
                await reader.read()
            ended.set()
            writer.transport.abort()

        server = await asyncio.start_server(serve, "127.0.0.1", 0)

        def resolve(name: str, port: int) -> list[str]:
            if during == "lookup":
                loop.call_soon_threadsafe(reached.set)
                go_on.wait(10)
            return [PUBLIC_ADDRESS]

        async def connect(address: str, port: int) -> socket.socket:
            if during == "connect":
                reached.set()
                await asyncio.sleep(60)
            sock = socket.socket()
            sockets.append(sock)
            sock.setblocking(False)
            await loop.sock_connect(sock, server.sockets[0].getsockname())
            return sock

        async def listen() -> None:
            scheme = "https" if during == "handshake" else "http"
            async with await Fetcher(resolve, connect).open(f"{scheme}://a.example.com/") as opened:
                async for _ in opened.chunks():
                    pass

        task = asyncio.create_task(listen())
        await asyncio.wait_for(reached.wait(), 5)
        await asyncio.sleep(0.05)
        assert not task.done()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 1)
        await asyncio.sleep(0)
        if sockets:
            await asyncio.wait_for(ended.wait(), 2)
            assert [sock.fileno() for sock in sockets] == [-1]
        server.close()

    try:
        run(test)
    finally:
        go_on.set()


def test_the_default_connection() -> None:
    """The ones that production uses, without the check, as they reach only the loopback here."""

    async def test(net: Net) -> None:
        server = await asyncio.start_server(lambda _, writer: writer.close(), "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        sock = await fetch.connect_to("127.0.0.1", port)
        assert sock.getpeername() == ("127.0.0.1", port)
        assert await asyncio.get_running_loop().sock_recv(sock, 1) == b""
        sock.close()
        server.close()
        with pytest.raises(OSError):
            await fetch.connect_to("127.0.0.1", port)
        assert fetch.look_up("127.1", 80) == ["127.0.0.1"]

    run(test)


def test_the_app_has_one(app: FastAPI) -> None:
    fetcher = app.state.radio_fetcher
    assert isinstance(fetcher, Fetcher)

    async def test(net: Net) -> None:
        net.fetcher = fetcher
        for host in ("localhost", "127.0.0.1", "[::1]"):
            assert await refusal(net, f"http://{host}/") == "not_allowed"

    run(test)
