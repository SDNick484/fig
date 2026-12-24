import io
import wave
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from fig.api import lab
from fig.app import create_app
from fig.config import Settings

TONES = {"low": (330, 20), "middle": (495, 20), "high": (740, 20), "split-1": (440, 10),
         "split-2": (440, 10)}  # fmt: skip


def _samples(data: bytes) -> tuple[np.ndarray, int]:
    with wave.open(io.BytesIO(data)) as sound:
        assert sound.getnchannels() == 1
        assert sound.getsampwidth() == 2
        frames = sound.readframes(sound.getnframes())
        return np.frombuffer(frames, dtype="<i2").astype(int), sound.getframerate()


def test_the_tones_have_the_right_pitch_and_length(client: TestClient) -> None:
    for name, (frequency, seconds) in TONES.items():
        response = client.get(f"/api/lab/tones/{name}.wav")
        assert response.status_code == 200
        assert response.headers["content-type"] == "audio/wav"
        # A copy from the browser's cache would make the offline cases lie.
        assert response.headers["cache-control"] == "no-store"
        samples, rate = _samples(response.content)
        assert len(samples) == rate * seconds
        rises = np.count_nonzero((samples[:-1] < 0) & (samples[1:] >= 0))
        assert rises == pytest.approx(frequency * seconds, abs=2)


def test_the_split_tone_joins_without_a_step(client: TestClient) -> None:
    first, _ = _samples(client.get("/api/lab/tones/split-1.wav").content)
    second, _ = _samples(client.get("/api/lab/tones/split-2.wav").content)
    largest = np.abs(np.diff(first)).max()
    assert abs(second[0] - first[-1]) <= largest + 1


def test_a_range_of_a_tone(client: TestClient) -> None:
    response = client.get("/api/lab/tones/low.wav", headers={"Range": "bytes=0-1"})
    assert response.status_code == 206
    assert response.content == b"RI"
    assert response.headers["content-range"].startswith("bytes 0-1/")


@pytest.mark.parametrize("name", ["nothing.wav", "low", "..%2Ffig.db"])
def test_unknown_tones(client: TestClient, name: str) -> None:
    assert client.get(f"/api/lab/tones/{name}").status_code == 404


def test_nothing_is_made_at_startup(client: TestClient, settings: Settings) -> None:
    assert client.get("/api/health").status_code == 200
    assert not (settings.data_dir / "cache" / "lab").exists()


@pytest.mark.parametrize("failure", ["missing", "failing"])
def test_without_a_working_ffmpeg(
    settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    tools = tmp_path / "tools"
    tools.mkdir()
    if failure == "failing":
        script = tools / "ffmpeg"
        # Writes part of the output, then fails.
        script.write_text('#!/bin/sh\nfor last; do :; done\necho part > "${last#file:}"\nexit 1\n')
        script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tools}:/bin:/usr/bin" if failure == "failing" else str(tools))
    with TestClient(create_app(settings)) as client:
        response = client.get("/api/lab/tones/low.wav")
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "lab_unavailable"
        assert client.get("/api/health").status_code == 200
        assert list((settings.data_dir / "cache" / "lab").iterdir()) == []
        # A later request tries again.
        monkeypatch.undo()
        assert client.get("/api/lab/tones/low.wav").status_code == 200


def test_tones_are_made_once(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    assert client.get("/api/lab/tones/low.wav").status_code == 200
    monkeypatch.setattr(lab, "_make", lambda *args: pytest.fail("made again"))
    assert client.get("/api/lab/tones/low.wav").status_code == 200


@pytest.mark.parametrize("path", ["/lab/playback", "/lab/playback/", "/lab/playback.html"])
def test_serves_the_lab_page(settings: Settings, tmp_path: Path, path: str) -> None:
    build = tmp_path / "dist"
    (build / "lab").mkdir(parents=True)
    (build / "index.html").write_text("<!doctype html><title>shell</title>")
    (build / "lab" / "playback.html").write_text("<!doctype html><title>lab</title>")
    response = TestClient(create_app(replace(settings, web_dir=build))).get(path)
    assert response.status_code == 200
    assert "lab" in response.text
    assert response.headers["cache-control"] == "no-cache"
