"""Frames of sound, and what is kept of them."""

import subprocess
from itertools import pairwise

import pytest

from fig.radio.frames import KEPT_BYTES, Frame, Framer, Kept, NoFrames
from tests.radio.made_up import MP3_BYTES, MP3_SECONDS, adts, mp3
from tests.timing import quick


def frames(sound: bytes, size: int = 0, framer: Framer | None = None) -> list[bytes]:
    framer = framer or Framer("mp3")
    size = size or max(len(sound), 1)
    return [
        frame.data
        for at in range(0, len(sound), size)
        for frame in framer.take(sound[at : at + size])
    ]


def each(sound: bytes) -> list[bytes]:
    return [sound[at : at + MP3_BYTES] for at in range(0, len(sound), MP3_BYTES)]


@pytest.mark.parametrize("size", [1, 5, 383, 384, 385, 1000, 0])
def test_frames_come_out_whole_wherever_a_chunk_ends(size: int) -> None:
    # The last one waits for the head of the next.
    assert frames(mp3(10), size) == each(mp3(9))


@pytest.mark.parametrize("size", [1, 100, 0])
def test_what_is_between_frames_is_left_out(size: int) -> None:
    tag = b"TAG" + b"\xff\xfb" * 60
    sound = b"half a frame" + mp3(3) + tag + mp3(3, 3) + b"\xff" + mp3(4, 6)
    assert frames(sound, size) == each(mp3(9))


@pytest.mark.parametrize("size", [1, 100, 0])
def test_a_frame_that_another_cuts_short_is_left_out(size: int) -> None:
    sound = mp3(3) + mp3(1, 99)[:200] + mp3(4, 3)
    assert frames(sound, size) == each(mp3(6))


def test_bit_rate_and_sample_rate_may_change() -> None:
    slower = (b"\xff\xfb\x54\x00" + bytes(188)) * 3  # 64 kbps
    other = (b"\xff\xfb\x90\x00" + bytes(413)) * 3  # 128 kbps at 44.1 kHz
    found = Framer("mp3").take(mp3(3) + slower + other + mp3(2))
    assert b"".join(frame.data for frame in found) == mp3(3) + slower + other + mp3(1)
    assert [round(frame.seconds * 1000, 1) for frame in found] == [24] * 6 + [26.1] * 3 + [24]


def test_times_of_other_kinds() -> None:
    def seconds(framer: Framer, sound: bytes) -> list[float]:
        return [frame.seconds for frame in framer.take(sound)]

    # MPEG 2 at 24 kHz and 64 kbps, and MPEG 2.5 at 8 kHz and 8 kbps
    assert seconds(Framer("mp3"), (b"\xff\xf3\x84\x00" + bytes(188)) * 3) == [576 / 24000] * 2
    assert seconds(Framer("mp3"), (b"\xff\xe3\x18\x00" + bytes(68)) * 3) == [576 / 8000] * 2
    assert seconds(Framer("aac"), adts(300) * 3) == [1024 / 48000] * 2
    # With SBR it plays at 48 kHz, and its head says 24.
    assert seconds(Framer("aac"), adts(300, hertz=6) * 3) == [1024 / 24000] * 2
    assert seconds(Framer("aac"), adts(300, blocks=1) * 3) == [2048 / 48000] * 2


@pytest.mark.parametrize(
    ("coding", "options"),
    [
        ("mp3", ["-c:a", "libmp3lame", "-q:a", "4", "-write_xing", "0", "-id3v2_version", "0"]),
        ("mp3", ["-c:a", "libmp3lame", "-ar", "22050", "-write_xing", "0", "-id3v2_version", "0"]),
        ("aac", ["-c:a", "aac", "-ar", "44100"]),
    ],
)
def test_sound_from_an_encoder(coding: str, options: list[str]) -> None:
    source = ["-f", "lavfi", "-i", "sine=duration=5"]
    form = "adts" if coding == "aac" else "mp3"
    command = ["ffmpeg", "-v", "error", *source, *options, "-f", form, "-"]
    sound = subprocess.run(command, capture_output=True, check=True).stdout
    found = Framer("aac" if coding == "aac" else "mp3").take(sound)
    joined = b"".join(frame.data for frame in found)
    assert sound.startswith(joined)
    assert len(sound) - len(joined) < 1500
    assert sum(frame.seconds for frame in found) == pytest.approx(5, abs=0.1)


@pytest.mark.parametrize("junk", [b"\0", b"\xff", b"<p>", b"\xff\xfb\x94\x00\x00", mp3(1)[:300]])
def test_no_frame_in_64_kb_is_no_sound(junk: bytes) -> None:
    framer = Framer("mp3")
    assert len(framer.take(mp3(3))) == 2
    long = junk * (70 * 1024 // len(junk))
    with pytest.raises(NoFrames):
        for at in range(0, len(long), 1024):
            framer.take(long[at : at + 1024])


def test_junk_between_frames_does_not_add_up() -> None:
    framer = Framer("mp3")
    count = sum(len(framer.take(bytes(40_000) + mp3(3, n * 3))) for n in range(10))
    assert count >= 29


def test_four_stations_with_a_minute_at_once_do_not_hold_up_the_server() -> None:
    sound = mp3(2500)

    def take() -> None:
        kept = Kept()
        framer = Framer("mp3")
        for at in range(0, len(sound), 16 * 1024):
            kept.add(framer.take(sound[at : at + 16 * 1024]))

    # It comes in chunks, and each gives way to everything else. This is all of them.
    quick(lambda: [take() for _ in range(4)], 0.2, "four minutes of sound")


# What is kept


def kept_of(count: int, size: int = MP3_BYTES, seconds: float = MP3_SECONDS) -> Kept:
    kept = Kept()
    for n in range(count):
        kept.add([Frame(n.to_bytes(4) * (size // 4), seconds)])
    return kept


def test_two_minutes_are_kept() -> None:
    kept = kept_of(10_000)
    assert kept.end == 10_000 * MP3_BYTES
    assert kept.end_time == pytest.approx(240)
    assert kept.end_time - kept.start_time == pytest.approx(120, abs=0.03)
    assert kept.start % MP3_BYTES == 0


def test_a_burst_is_cut_like_the_same_in_parts() -> None:
    whole = Kept()
    whole.add([Frame(bytes(MP3_BYTES), MP3_SECONDS)] * 10_000)
    assert whole.start == kept_of(10_000).start


def test_6_mb_are_the_most() -> None:
    kept = kept_of(4000, size=4000)
    assert kept.end_time - kept.start_time < 60
    assert KEPT_BYTES - 4000 < kept.end - kept.start <= KEPT_BYTES


def test_reading_goes_on_at_any_byte() -> None:
    kept = kept_of(100)
    whole = kept.read(0, 10**9)
    assert len(whole) == 100 * MP3_BYTES
    for place in (0, 1, 383, 384, 385, 20_000, len(whole) - 1, len(whole)):
        at, read = place, b""
        while piece := kept.read(at, 1000):
            assert (at + len(piece)) % MP3_BYTES == 0
            at += len(piece)
            read += piece
        assert read == whole[place:]


def test_a_time_is_the_frame_that_plays_then() -> None:
    kept = kept_of(100)
    assert kept.frame_at(0) == 0
    assert kept.frame_at(0.0239) == 0
    assert kept.frame_at(0.0241) == MP3_BYTES
    assert kept.frame_at(99) == kept.end
    assert kept.last(0.25) == kept.end - 10 * MP3_BYTES
    assert kept.last(60) == 0


def test_a_place_that_is_gone_has_about_its_time() -> None:
    kept = kept_of(10_000)
    assert kept.time_at(1000 * MP3_BYTES) == pytest.approx(24)
    assert all(a <= b for a, b in pairwise([kept.time_at(0), kept.time_at(kept.start)]))
