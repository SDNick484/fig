"""The moodbar builder, against the literal translation in reference.py."""

import os
import subprocess
import sys
import textwrap
from collections.abc import Callable, Iterator
from pathlib import Path

import numpy as np
import pytest
from numpy.typing import NDArray

from fig.moodbar import decode
from fig.moodbar.builder import MoodbarBuilder, build_moodbar
from fig.moodbar.decode import DecodeError, decode_mono
from tests.moodbar.reference import dft, reference_frames, reference_moodbar

RATES = [8000, 11025, 22050, 44100, 48000, 96000]
Samples = NDArray[np.float32]


def times(rate: int, seconds: float) -> NDArray[np.float64]:
    return np.arange(int(rate * seconds)) / rate


def noise(rate: int, seconds: float = 3.05) -> Samples:
    t = times(rate, seconds)
    wave = np.random.default_rng(15).standard_normal(len(t)) * 0.2
    return (wave * (1 + np.sin(3 * t))).astype(np.float32)


def sweep(rate: int, seconds: float = 3.05) -> Samples:
    t = times(rate, seconds)
    return (0.5 * np.sin(2 * np.pi * (20 * t + 0.2 * rate / seconds * t * t))).astype(np.float32)


def silence(rate: int, seconds: float = 3.05) -> Samples:
    return np.zeros(int(rate * seconds), np.float32)


def tone(rate: int, seconds: float = 3.05, frequency: float = 440) -> Samples:
    return (0.5 * np.sin(2 * np.pi * frequency * times(rate, seconds))).astype(np.float32)


def two_parts(rate: int, seconds: float = 3.05) -> Samples:
    half = seconds / 2
    return np.concatenate([1.6 * tone(rate, half, 80), 0.6 * tone(rate, half, 0.4 * rate)])


def one_block_rfft(samples: list[float]) -> list[complex]:
    """numpy's transform, called for one block, so both sides round it the same way.

    Rounding differs in the last bits between FFT libraries. In a periodic signal the
    intervals differ by no more than that, and normalization stretches it to full
    scale, so bytes can only be compared over the same transform. That numpy's agrees
    with the definition is test_transform_matches_the_definition.
    """
    with np.errstate(invalid="ignore"):
        result: list[complex] = np.fft.rfft(np.array(samples, dtype=np.float64)).tolist()
    return result


def ours(samples: Samples, rate: int, block: int | None = None) -> bytes:
    builder = MoodbarBuilder(rate)
    for start in range(0, len(samples), block or max(len(samples), 1)):
        builder.add(samples[start : start + (block or len(samples))])
    return builder.finish()


def assert_same(samples: Samples, rate: int) -> bytes:
    """The same value for every interval, to the last bit, and the same bytes."""
    reference = reference_frames(samples.tolist(), rate, one_block_rfft)
    builder = MoodbarBuilder(rate)
    builder.add(samples)
    expected = np.array([(f.r, f.g, f.b) for f in reference.frames]).reshape(-1, 3)
    np.testing.assert_array_equal(builder.frames(), expected)
    result = builder.finish()
    assert result == reference.finish(1000)
    return result


# Against the reference


@pytest.mark.parametrize("rate", RATES)
@pytest.mark.parametrize("signal", [noise, sweep, silence, tone, two_parts])
def test_matches_reference(signal: Callable[[int], Samples], rate: int) -> None:
    assert len(assert_same(signal(rate), rate)) == 3000


def test_transform_matches_the_definition() -> None:
    for samples in (noise(8000, 0.05)[:254], two_parts(8000, 0.05)[:254]):
        exact = dft(samples.tolist())
        np.testing.assert_allclose(one_block_rfft(samples.tolist()), exact, rtol=0, atol=1e-12)


def test_matches_reference_with_its_own_transform() -> None:
    """Nothing shared at all. Noise is far from the cases where rounding shows."""
    samples = noise(8000, 2.0)
    assert ours(samples, 8000) == reference_moodbar(samples.tolist(), 8000)


def test_more_intervals_than_columns() -> None:
    assert_same(noise(8000, 123.4), 8000)


# 2000 and 2539 Hz have intervals shorter than one transform, and at 11175 Hz the
# longer intervals hold one block more than the others.
@pytest.mark.parametrize("rate", [10, 2000, 2539, 2540, 5000, 11175])
def test_unusual_rates(rate: int) -> None:
    assert_same(noise(rate, max(3.05, 40 / rate)), rate)


def test_clipped_input() -> None:
    samples = np.clip(noise(44100) * 20, -1, 1)
    assert np.mean(np.abs(samples) == 1) > 0.5
    assert_same(samples, 44100)


@pytest.mark.parametrize("value", [np.nan, np.inf, -np.inf])
def test_nan_and_infinity(value: float) -> None:
    samples = noise(8000)
    samples[12345] = value
    assert_same(samples, 8000)


@pytest.mark.parametrize(("samples", "size"), [(0, 0), (799, 0), (800, 3000), (801, 3000)])
def test_around_one_interval(samples: int, size: int) -> None:
    assert len(assert_same(noise(8000)[:samples], 8000)) == size


@pytest.mark.parametrize("block", [1000, 1102, 7919, 110250])
def test_block_size_does_not_matter(block: int) -> None:
    samples = noise(11025, 12.0)
    assert ours(samples, 11025, block) == ours(samples, 11025)


@pytest.mark.parametrize("rate", [-1, 0, 9])
def test_impossible_rate(rate: int) -> None:
    with pytest.raises(ValueError, match="sample rate"):
        MoodbarBuilder(rate)


# What the bytes mean


def test_each_interval_starts_fresh() -> None:
    """At 8000 Hz an interval is 800 samples: three blocks of 254, and 38 left over."""
    samples = noise(8000)
    changed = samples.copy()
    for start in range(0, len(changed) - 800, 800):
        changed[start + 762 : start + 800] = 0.9
    assert ours(changed, 8000) == ours(samples, 8000)
    changed[800 * 7 + 761] = 0.9
    assert ours(changed, 8000) != ours(samples, 8000)


def test_silence_is_black() -> None:
    assert ours(silence(44100), 44100) == bytes(3000)


def band_noise(rate: int, low: float, high: float) -> Samples:
    """A second of noise between two frequencies, peaking at half of full scale."""
    spectrum = np.fft.rfft(np.random.default_rng(3).standard_normal(rate))
    hertz = np.fft.rfftfreq(rate, 1 / rate)
    spectrum[(hertz < low) | (hertz > high)] = 0
    wave = np.fft.irfft(spectrum)
    return (0.5 * wave / np.abs(wave).max()).astype(np.float32)


@pytest.mark.parametrize(("low", "high", "strongest"), [(30, 500, 0), (8000, 15000, 2)])
def test_bass_is_red_and_treble_is_blue(low: float, high: float, strongest: int) -> None:
    """A loud second of only bass or only treble, between seconds of quiet full noise.

    The quiet parts matter. Each color is stretched on its own, and the transform has
    no window, so a little of any sound reaches all three: bass and nothing else is
    almost white, here and in the C++.
    """
    quiet = 0.05 * np.random.default_rng(4).standard_normal(44100).astype(np.float32)
    samples = np.concatenate([quiet, band_noise(44100, low, high), quiet])
    colors = np.frombuffer(assert_same(samples, 44100), np.uint8).reshape(1000, 3)
    loud = colors[350:650].mean(axis=0)
    assert loud[strongest] > 200
    assert loud[strongest] > loud.sum() / 2


# Decoding


def write_wav(path: Path, samples: Samples, rate: int, *extra: str) -> Path:
    channels = 1 if samples.ndim == 1 else samples.shape[1]
    subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-f", "f32le", "-ar", str(rate),
         "-ac", str(channels), "-i", "pipe:0", *(extra or ("-c:a", "pcm_f32le")), f"file:{path}"],
        input=samples.astype("<f4").tobytes(), check=True,
    )  # fmt: skip
    return path


def decoded(path: Path, rate: int) -> Samples:
    return np.concatenate(list(decode_mono(path, rate)))


def test_decodes_floats_at_the_files_rate(tmp_path: Path) -> None:
    samples = noise(11025) * 5  # beyond 1.0, which must not be clipped
    path = write_wav(tmp_path / "a.wav", samples, 11025)
    np.testing.assert_array_equal(decoded(path, 11025), samples)
    assert build_moodbar(path, 11025) == ours(samples, 11025)


def test_stereo_is_averaged(tmp_path: Path) -> None:
    left, right = noise(8000), sweep(8000)
    path = write_wav(tmp_path / "a.wav", np.stack([left, right], axis=1), 8000)
    np.testing.assert_allclose(decoded(path, 8000), (left + right) / 2, rtol=0, atol=1e-7)


def test_first_audio_stream_only(tmp_path: Path) -> None:
    first = write_wav(tmp_path / "1.wav", tone(8000, 1.0), 8000)
    second = write_wav(tmp_path / "2.wav", noise(8000, 2.0), 8000)
    both = tmp_path / "both.mka"
    subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-i", first, "-i", second,
         "-map", "0", "-map", "1", "-c", "copy", both], check=True,
    )  # fmt: skip
    np.testing.assert_array_equal(decoded(both, 8000), tone(8000, 1.0))


@pytest.mark.parametrize("name", ["-dash.wav", "a:b %d.wav", os.fsdecode(b"\xff\xfe.wav")])
def test_awkward_file_names(name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write_wav(tmp_path / "a.wav", noise(8000), 8000).rename(tmp_path / name)
    monkeypatch.chdir(tmp_path)
    assert len(build_moodbar(Path(name), 8000)) == 3000


@pytest.mark.parametrize(
    "name",
    ["Alex Band/First Light/01 Morning.mp3", "Sam Trio/Second Wind/02 Gust.m4a"],
)  # the first has an embedded cover
def test_compressed_files(name: str, library: Path) -> None:
    assert len(build_moodbar(library / name, 44100)) == 3000


def test_too_short_for_a_moodbar(tmp_path: Path) -> None:
    assert build_moodbar(write_wav(tmp_path / "a.wav", noise(8000)[:799], 8000), 8000) == b""


@pytest.mark.parametrize("value", [np.nan, np.inf, -np.inf])
def test_broken_samples_are_silence(value: float, tmp_path: Path) -> None:
    """In the builder one of them blackens a whole color, so they stop at the decoder."""
    samples = noise(8000)
    samples[12345] = value
    path = write_wav(tmp_path / "a.wav", samples, 8000)
    samples[12345] = 0
    np.testing.assert_array_equal(decoded(path, 8000), samples)


def test_ten_seconds_at_a_time(tmp_path: Path) -> None:
    path = write_wav(tmp_path / "a.wav", noise(8000, 25.0), 8000)
    assert [len(block) for block in decode_mono(path, 8000)] == [80000, 80000, 40000]
    pauses: list[None] = []
    build_moodbar(path, 8000, lambda: pauses.append(None))
    assert len(pauses) >= 2


# Failure


def test_not_audio(tmp_path: Path) -> None:
    path = tmp_path / "a.mp3"
    path.write_text("not a song")
    with pytest.raises(DecodeError):
        build_moodbar(path, 44100)


def test_missing_file(tmp_path: Path) -> None:
    with pytest.raises(DecodeError, match="No such file"):
        build_moodbar(tmp_path / "gone.flac", 44100)


def test_no_audio_at_all(tmp_path: Path) -> None:
    with pytest.raises(DecodeError):
        build_moodbar(write_wav(tmp_path / "a.wav", noise(8000)[:0], 8000), 8000)


@pytest.fixture
def flac(tmp_path: Path) -> Path:
    return write_wav(tmp_path / "a.flac", noise(44100, 10.0), 44100, "-c:a", "flac")


def test_cut_off_file(flac: Path) -> None:
    """ffmpeg 9 logs an error for this and still exits with 0."""
    whole = flac.read_bytes()
    flac.write_bytes(whole[: len(whole) // 2])
    with pytest.raises(DecodeError):
        build_moodbar(flac, 44100)


def test_junk_after_the_sound_is_harmless(flac: Path) -> None:
    """Old tags end up there. ffmpeg logs errors, but every sample was decoded."""
    expected = build_moodbar(flac, 44100)
    with flac.open("ab") as file:
        file.write(b"junk" * 500)
    assert build_moodbar(flac, 44100) == expected


@pytest.fixture
def fake_ffmpeg(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[[str], None]:
    """Puts a Python script in ffmpeg's place."""

    def install(script: str) -> None:
        folder = tmp_path / "bin"
        folder.mkdir()
        program = folder / "ffmpeg"
        program.write_text(f"#!{sys.executable}\nimport os, sys, time\n{textwrap.dedent(script)}")
        program.chmod(0o755)
        monkeypatch.setenv("PATH", str(folder), prepend=os.pathsep)

    return install


def test_exit_code_after_sound(fake_ffmpeg: Callable[[str], None], tmp_path: Path) -> None:
    fake_ffmpeg("os.write(1, bytes(40000)); os.write(2, b'disk on fire'); sys.exit(3)")
    with pytest.raises(DecodeError, match="disk on fire"):
        build_moodbar(tmp_path / "a.wav", 8000)


def test_silent_exit_without_sound(fake_ffmpeg: Callable[[str], None], tmp_path: Path) -> None:
    fake_ffmpeg("")
    with pytest.raises(DecodeError, match="no audio"):
        build_moodbar(tmp_path / "a.wav", 8000)


def test_read_error_half_way(fake_ffmpeg: Callable[[str], None], flac: Path) -> None:
    """ffmpeg 9 exits with 0 when the disk fails, and only its messages tell."""
    fake_ffmpeg("os.write(1, bytes(4 * 5 * 44100)); os.write(2, b'Input/output error')")
    with pytest.raises(DecodeError, match=r"5\.0 of 10\.0 seconds.*Input/output error"):
        build_moodbar(flac, 44100)


def test_messages_and_no_known_length(fake_ffmpeg: Callable[[str], None], tmp_path: Path) -> None:
    fake_ffmpeg("os.write(1, bytes(40000)); os.write(2, b'bad frame')")
    with pytest.raises(DecodeError, match="incomplete"):
        build_moodbar(tmp_path / "gone.flac", 8000)


def test_many_messages_do_not_block(fake_ffmpeg: Callable[[str], None], tmp_path: Path) -> None:
    fake_ffmpeg("sys.stderr.write('x' * 5_000_000 + ' the end'); sys.exit(1)")
    with pytest.raises(DecodeError, match="the end") as caught:
        build_moodbar(tmp_path / "a.wav", 8000)
    assert len(str(caught.value)) < 5000


@pytest.fixture
def started(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[subprocess.Popen[bytes]]]:
    """The processes that decoding started."""
    processes: list[subprocess.Popen[bytes]] = []

    class Recorded(subprocess.Popen[bytes]):
        def __init__(self, *args: object, **kwargs: object) -> None:
            super().__init__(*args, **kwargs)  # type: ignore[call-overload]
            processes.append(self)

    monkeypatch.setattr(decode.subprocess, "Popen", Recorded)
    yield processes
    for process in processes:
        process.kill()
        process.wait()


ENDLESS = "while True: os.write(1, bytes(65536))"


def test_ends_ffmpeg_when_pause_raises(
    fake_ffmpeg: Callable[[str], None], started: list[subprocess.Popen[bytes]], tmp_path: Path
) -> None:
    fake_ffmpeg(ENDLESS)

    def pause() -> None:
        assert started[0].poll() is None
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        build_moodbar(tmp_path / "a.wav", 8000, pause)
    assert started[0].returncode is not None  # set only once it was reaped


def test_ends_ffmpeg_when_the_caller_stops(
    fake_ffmpeg: Callable[[str], None], started: list[subprocess.Popen[bytes]], tmp_path: Path
) -> None:
    fake_ffmpeg(ENDLESS)
    blocks = decode_mono(tmp_path / "a.wav", 8000)
    next(blocks)
    assert started[0].poll() is None
    blocks.close()
    assert started[0].returncode is not None


# Memory

MEASURE = """
import re, sys
from pathlib import Path
from fig.moodbar.builder import build_moodbar

assert len(build_moodbar(Path(sys.argv[1]), 44100)) == 3000
# Not ru_maxrss, which starts at the size of the process that started this one.
print(int(re.search(r"VmHWM:\\s+(\\d+) kB", Path("/proc/self/status").read_text())[1]) // 1024)
"""


def test_an_hour_uses_little_memory(tmp_path: Path) -> None:
    path = tmp_path / "hour.flac"  # silence, so a small file
    subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi",
         "-i", "anullsrc=r=44100:cl=mono", "-t", "3600", path], check=True,
    )  # fmt: skip
    peak = subprocess.run(
        [sys.executable, "-c", MEASURE, path], check=True, capture_output=True, text=True
    )
    assert int(peak.stdout) < 150
