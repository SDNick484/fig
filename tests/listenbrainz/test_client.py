import json
import logging

import httpx
import pytest

from fig import __version__
from fig.listenbrainz.client import Play, TooManyRequests
from fig.providers.http import Limits, Unavailable
from tests.listenbrainz.fake import TOKEN_A, Dropped, FakeListenBrainz

UUIDS = [f"{n}1111111-2222-3333-4444-555555555555" for n in "abcd"]


def play(**changes: object) -> Play:
    values: dict[str, object] = {
        "event_id": "e1",
        "started_at": 1_700_000_000,
        "title": "Title",
        "artist": "Artist",
        "album": "Album",
        "length_ms": 200_000,
        "mb_artist_id": UUIDS[0],
        "mb_release_id": UUIDS[1],
        "mb_release_group_id": UUIDS[2],
        "mb_recording_id": UUIDS[3],
    }
    return Play(**{**values, **changes})  # type: ignore[arg-type]


OURS = {
    "media_player": "fig",
    "media_player_version": __version__,
    "submission_client": "fig",
    "submission_client_version": __version__,
}


def test_a_listen_has_these_keys_and_no_others() -> None:
    assert json.loads(play().listen()) == {
        "listened_at": 1_700_000_000,
        "track_metadata": {
            "artist_name": "Artist",
            "track_name": "Title",
            "release_name": "Album",
            "additional_info": {
                **OURS,
                "duration_ms": 200_000,
                "artist_mbids": [UUIDS[0]],
                "release_mbid": UUIDS[1],
                "release_group_mbid": UUIDS[2],
                "recording_mbid": UUIDS[3],
            },
        },
    }


@pytest.mark.parametrize("bad", ["", "not-an-id", UUIDS[0] + "0", UUIDS[0] + "\n"])
@pytest.mark.parametrize("length", [None, 0])
def test_what_is_unknown_or_malformed_is_left_out(bad: str, length: int | None) -> None:
    listen = play(
        album=" ",
        length_ms=length,
        mb_artist_id=bad,
        mb_release_id=bad,
        mb_release_group_id=bad,
        mb_recording_id=bad,
    ).listen()
    assert json.loads(listen)["track_metadata"] == {
        "artist_name": "Artist",
        "track_name": "Title",
        "additional_info": OURS,
    }


def test_the_token_goes_into_one_header(fake: FakeListenBrainz) -> None:
    client = fake.client()
    assert client.user_name(TOKEN_A) == "alex_lb"
    assert client.submit(TOKEN_A, [play().listen()]) == "ok"
    for path, headers, body in fake.requests:
        assert headers.pop("authorization") == f"Token {TOKEN_A}"
        assert TOKEN_A not in path + str(headers) + body.decode()
    assert fake.requests[1][1]["content-type"] == "application/json"


def test_an_unknown_token(fake: FakeListenBrainz) -> None:
    assert fake.client().user_name("something") is None
    fake.script = [401]
    assert fake.client().user_name(TOKEN_A) is None


@pytest.mark.parametrize("text", ["", "two words", "a\nb", "a\r\nHost: x", "é", "x" * 201])
def test_text_that_cannot_be_a_token_is_not_sent(fake: FakeListenBrainz, text: str) -> None:
    assert fake.client().user_name(text) is None
    assert fake.requests == []


@pytest.mark.parametrize("status", [204, 302, 400, 403, 404, 500, 503])
def test_no_clear_answer_about_a_token(fake: FakeListenBrainz, status: int) -> None:
    fake.script = [status]
    fake.headers = {"location": "https://elsewhere.example.com/"}
    with pytest.raises(Unavailable):
        fake.client().user_name(TOKEN_A)
    assert len(fake.requests) == 1  # a redirect is not followed


def test_a_valid_token_without_a_name_is_no_answer(fake: FakeListenBrainz) -> None:
    fake.accounts[TOKEN_A] = ""
    with pytest.raises(Unavailable):
        fake.client().user_name(TOKEN_A)


@pytest.mark.parametrize(
    ("header", "seconds"), [("7", 7), ("0", 1), ("soon", 60), (None, 60), ("9999999", 86400)]
)
def test_the_pause_they_ask_for(fake: FakeListenBrainz, header: str | None, seconds: float) -> None:
    fake.script = [429]
    fake.headers = {} if header is None else {"X-RateLimit-Reset-In": header}
    with pytest.raises(TooManyRequests) as error:
        fake.client().submit(TOKEN_A, [play().listen()])
    assert error.value.seconds == seconds


def test_at_most_one_request_in_a_second(fake: FakeListenBrainz) -> None:
    slept: list[float] = []
    client = fake.client(Limits(clock=lambda: sum(slept), sleep=slept.append))
    client.user_name(TOKEN_A)
    client.submit(TOKEN_A, [play().listen()])
    client.submit(TOKEN_A, [play().listen()])
    assert slept == [1, 1]


def test_an_answer_counts_although_its_body_breaks_off(fake: FakeListenBrainz) -> None:
    class Broken(httpx.SyncByteStream):
        def __iter__(self):  # type: ignore[no-untyped-def]
            yield b'{"sta'
            raise httpx.ReadError("gone")

    answer = httpx.Response(200, stream=Broken())
    fake.handle_request = lambda request: answer  # type: ignore[method-assign]
    assert fake.client().submit(TOKEN_A, [play().listen()]) == "ok"


def test_nothing_is_sent_with_providers_turned_off(fake: FakeListenBrainz) -> None:
    with pytest.raises(Unavailable):
        fake.client(enabled=False).user_name(TOKEN_A)
    assert fake.requests == []


@pytest.mark.parametrize(
    "error",
    [
        httpx.ConnectError(f"Token {TOKEN_A}"),
        httpx.LocalProtocolError(f"Illegal header value b'Token {TOKEN_A}'"),
        Dropped(httpx.ReadTimeout(f"Token {TOKEN_A}")),
        ValueError(TOKEN_A),
    ],
)
def test_an_exception_does_not_hold_the_token(
    fake: FakeListenBrainz, error: Exception | Dropped, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)

    def chatty() -> None:
        logging.getLogger("httpcore.http11").debug("headers %s", TOKEN_A)

    fake.during = chatty
    fake.script = [error]
    with pytest.raises(Unavailable) as caught:
        fake.client().submit(TOKEN_A, [play().listen()])
    logging.getLogger("test").error("it failed", exc_info=caught.value)
    assert "it failed" in caplog.text
    assert TOKEN_A not in caplog.text
    assert caught.value.__context__ is None and caught.value.__cause__ is None
