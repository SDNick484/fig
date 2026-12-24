import io
import json
import subprocess
from pathlib import Path

import mutagen
import pytest
from mutagen.flac import FLAC
from mutagen.id3 import ID3
from PIL import Image

from scripts.make_fixtures import FIXTURES, Fixture


def probe(path: Path) -> dict[str, object]:
    command = ["ffprobe", "-v", "error", "-of", "json", "-show_streams", "-show_format", str(path)]
    result = subprocess.run(command, capture_output=True, check=True, text=True)
    assert result.stderr == ""
    data: dict[str, object] = json.loads(result.stdout)
    return data


@pytest.mark.parametrize("fixture", FIXTURES, ids=lambda f: f.path)
def test_ffprobe_reads_each_file(library: Path, fixture: Fixture) -> None:
    data = probe(library / fixture.path)
    audio = [s for s in data["streams"] if s["codec_type"] == "audio"]  # type: ignore[attr-defined]
    expected = {"wav": "pcm_s16le"}.get(fixture.codec, fixture.codec)
    assert [s["codec_name"] for s in audio] == [expected]
    assert int(audio[0]["sample_rate"]) == fixture.sample_rate
    duration = float(data["format"]["duration"])  # type: ignore[index]
    assert duration == pytest.approx(fixture.seconds, abs=0.1)
    assert 1 <= fixture.seconds <= 4


def test_every_format_is_there() -> None:
    codecs = {f.codec for f in FIXTURES}
    assert codecs == {"mp3", "flac", "vorbis", "opus", "aac", "alac", "wav"}
    assert len({f.path for f in FIXTURES}) == len(FIXTURES)


def test_the_manifest_lists_every_audio_file(library: Path) -> None:
    sidecars = {".lrc", ".mood"}
    found = {
        str(p.relative_to(library))
        for p in library.rglob("*")
        if p.is_file() and p.suffix not in sidecars
    }
    assert found == {f.path for f in FIXTURES}


def test_tags_match_the_manifest(library: Path) -> None:
    for fixture in FIXTURES:
        tags = mutagen.File(library / fixture.path, easy=True)
        assert tags is not None, fixture.path
        if fixture.codec == "wav":
            continue  # mutagen has no easy keys for WAV
        assert (tags.get("title") or [""])[0] == fixture.title, fixture.path
        assert (tags.get("artist") or [""])[0] == fixture.artist, fixture.path
        assert (tags.get("album") or [""])[0] == fixture.album, fixture.path


def one(predicate: str) -> Fixture:
    matches = [f for f in FIXTURES if predicate in f.features]
    assert len(matches) == 1, predicate
    return matches[0]


def test_untagged(library: Path) -> None:
    path = library / one("untagged").path
    tags = mutagen.File(path)
    assert not tags.tags


def test_cover_and_lyrics(library: Path) -> None:
    path = library / one("cover").path
    assert path.suffix == ".mp3"
    tags = ID3(path)
    [picture] = tags.getall("APIC")
    with Image.open(io.BytesIO(picture.data)) as image:
        assert image.size == (600, 600)
    assert "First line" in tags.getall("USLT")[0].text


def test_musicbrainz_ids(library: Path) -> None:
    fixture = one("musicbrainz")
    tags = FLAC(library / fixture.path)
    for key in [
        "musicbrainz_artistid",
        "musicbrainz_albumartistid",
        "musicbrainz_albumid",
        "musicbrainz_releasegroupid",
        "musicbrainz_trackid",
    ]:
        assert len(tags[key][0]) == 36


def test_compilation() -> None:
    tracks = [f for f in FIXTURES if "compilation" in f.features]
    assert len(tracks) == 3
    assert len({f.artist for f in tracks}) == 3
    assert len({(f.album, str(Path(f.path).parent)) for f in tracks}) == 1
    assert [f.track_no for f in tracks] == [1, 2, 3]


def test_sidecars(library: Path) -> None:
    lrc = (library / one("lrc").path).with_suffix(".lrc").read_text()
    assert lrc.startswith("[00:")
    mood = (library / one("mood").path).with_suffix(".mood").read_bytes()
    assert len(mood) == 3000
