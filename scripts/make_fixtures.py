#!/usr/bin/env python3
"""Write a small music library of short tones, for tests and local development.

Usage: make_fixtures.py [--smoke] folder

FIXTURES says what each file holds. A file with a special property names it in
`features`: untagged, cover (with lyrics), musicbrainz, compilation, lrc, mood.
--smoke adds the songs in SMOKE, for the browser smoke test.
"""

import io
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import mutagen
from mutagen.aiff import AIFF
from mutagen.id3 import APIC, ID3, TALB, TCON, TDRC, TIT2, TPE1, TPE2, TRCK, USLT
from mutagen.wave import WAVE
from PIL import Image, ImageDraw


@dataclass(frozen=True)
class Fixture:
    path: str
    codec: str  # as fig names it: mp3, aac, alac, flac, vorbis, opus, wav, or aiff
    seconds: float
    sample_rate: int = 44100
    title: str = ""
    artist: str = ""
    album: str = ""
    album_artist: str = ""
    track_no: int | None = None
    year: int | None = None
    genre: str = ""
    features: frozenset[str] = frozenset()


def _album(
    folder: str, artist: str, album: str, year: int, genre: str, tracks: list[Fixture]
) -> list[Fixture]:
    return [
        Fixture(
            path=f"{folder}/{t.path}",
            codec=t.codec,
            seconds=t.seconds,
            sample_rate=t.sample_rate,
            title=t.title,
            artist=t.artist or artist,
            album=album,
            album_artist=t.album_artist,
            track_no=number,
            year=year,
            genre=genre,
            features=t.features,
        )
        for number, t in enumerate(tracks, start=1)
    ]


def _track(path: str, codec: str, seconds: float, title: str, **extra: object) -> Fixture:
    features = frozenset(str(extra.pop("feature", "")).split())
    return Fixture(path, codec, seconds, title=title, features=features, **extra)  # type: ignore[arg-type]


FIXTURES: list[Fixture] = [
    *_album(
        "Alex Band/First Light",
        "Alex Band",
        "First Light",
        1997,
        "Rock",
        [
            _track("01 Morning.mp3", "mp3", 2.0, "Morning", feature="cover"),
            _track("02 Noon.flac", "flac", 3.0, "Noon", sample_rate=48000, feature="musicbrainz"),
            _track("03 Dusk.ogg", "vorbis", 1.0, "Dusk", feature="lrc"),
        ],
    ),
    *_album(
        "Sam Trio/Second Wind",
        "Sam Trio",
        "Second Wind",
        2004,
        "Jazz",
        [
            _track("01 Breeze.opus", "opus", 2.0, "Breeze", sample_rate=48000),
            _track("02 Gust.m4a", "aac", 2.0, "Gust", feature="mood"),
            _track("03 Calm.m4a", "alac", 1.0, "Calm"),
            _track("04 Still.wav", "wav", 1.0, "Still"),
        ],
    ),
    *_album(
        "Compilations/Road Songs",
        "",
        "Road Songs",
        2010,
        "Pop",
        [
            _track("01 Start.mp3", "mp3", 1.0, "Start", artist="Alex Band", feature="compilation"),
            _track("02 Middle.mp3", "mp3", 1.0, "Middle", artist="Sam Trio",
                   feature="compilation"),
            _track("03 Finish.mp3", "mp3", 4.0, "Finish", artist="Jordan", feature="compilation"),
        ],
    ),
    Fixture("Loose/untagged.mp3", "mp3", 1.0, features=frozenset({"untagged"})),
]  # fmt: skip

# Of Low Tide, the first and the last song are long enough to do something while they play, and the
# browser gets them as they are. The middle one ends soon, and is always converted, because fig asks
# no browser about AIFF. All are under 31 seconds, so each counts as played when it ends.
SMOKE: list[Fixture] = _album(
    "Jordan Vale/Low Tide",
    "Jordan Vale",
    "Low Tide",
    2015,
    "Folk",
    [
        _track("01 Harbor.mp3", "mp3", 25.0, "Harbor", feature="cover"),
        _track("02 Lantern.aiff", "aiff", 6.0, "Lantern"),
        _track("03 Meadow.mp3", "mp3", 25.0, "Meadow"),
    ],
) + _album(
    # For the endless playlist: more songs than the 16 it starts with, so that each song change
    # makes it longer, and short, so that the changes come soon. The album has no cover.
    "Robin Reed/Short Walks",
    "Robin Reed",
    "Short Walks",
    2020,
    "Signal",
    [_track(f"{n:02} Walk.mp3", "mp3", 4.0, f"Walk {n:02}") for n in range(1, 21)],
)
# For similar songs: a kind of its own, decades from the two albums above, so that only these songs
# fit each other. One artist, so that no limit per artist holds the picks back. The first album is
# the playlist to start from, and the second has more songs than the 15 picks.
for _name, _word, _count in (("Tin Cups", "Cup", 3), ("Washboard Days", "Rag", 18)):
    SMOKE += _album(
        f"Casey Lark/{_name}",
        "Casey Lark",
        _name,
        1962,
        "Skiffle",
        [
            _track(f"{n:02} {_word}.mp3", "mp3", 4.0, f"{_word} {n:02}")
            for n in range(1, _count + 1)
        ],
    )

LYRICS = "First line\nSecond line"
LRC = "[00:00.00]First line\n[00:00.50]Second line\n"
MUSICBRAINZ = {
    "musicbrainz_artistid": "11111111-1111-4111-8111-111111111111",
    "musicbrainz_albumartistid": "11111111-1111-4111-8111-111111111111",
    "musicbrainz_albumid": "22222222-2222-4222-8222-222222222222",
    "musicbrainz_releasegroupid": "33333333-3333-4333-8333-333333333333",
    "musicbrainz_trackid": "44444444-4444-4444-8444-444444444444",
}
_ENCODERS = {
    "mp3": ["-c:a", "libmp3lame", "-b:a", "128k", "-id3v2_version", "0", "-write_id3v1", "0"],
    "flac": ["-c:a", "flac"],
    "vorbis": ["-c:a", "libvorbis"],
    "opus": ["-c:a", "libopus"],
    "aac": ["-c:a", "aac", "-b:a", "128k"],
    "alac": ["-c:a", "alac"],
    "wav": ["-c:a", "pcm_s16le"],
    "aiff": ["-c:a", "pcm_s16be"],
}


def _encode(target: Path, fixture: Fixture, frequency: int) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tone = f"sine=frequency={frequency}:sample_rate={fixture.sample_rate}"
    subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", tone,
         "-t", str(fixture.seconds), "-ac", "2", "-map_metadata", "-1",
         "-fflags", "+bitexact", "-flags:a", "+bitexact",
         *_ENCODERS[fixture.codec], f"file:{target}"],
        check=True,
    )  # fmt: skip


def _cover() -> bytes:
    image = Image.new("RGB", (600, 600), (138, 42, 91))
    ImageDraw.Draw(image).ellipse((150, 150, 450, 450), fill=(217, 229, 244))
    out = io.BytesIO()
    image.save(out, "JPEG")
    return out.getvalue()


def _text_frames(fixture: Fixture) -> list[object]:
    values = [
        (TIT2, fixture.title),
        (TPE1, fixture.artist),
        (TPE2, fixture.album_artist),
        (TALB, fixture.album),
        (TRCK, str(fixture.track_no or "")),
        (TDRC, str(fixture.year or "")),
        (TCON, fixture.genre),
    ]
    return [frame(encoding=3, text=value) for frame, value in values if value]


def _tag(path: Path, fixture: Fixture) -> None:
    if "untagged" in fixture.features:
        return
    if fixture.codec == "mp3":
        id3 = ID3()
        for frame in _text_frames(fixture):
            id3.add(frame)
        if "cover" in fixture.features:
            id3.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="", data=_cover()))
            id3.add(USLT(encoding=3, lang="eng", desc="", text=LYRICS))
        id3.save(path)
    elif fixture.codec in ("wav", "aiff"):
        file = WAVE(path) if fixture.codec == "wav" else AIFF(path)
        file.add_tags()
        for frame in _text_frames(fixture):
            file.tags.add(frame)
        file.save()
    else:
        audio = mutagen.File(path, easy=True)
        if audio.tags is None:
            audio.add_tags()
        values = {
            "title": fixture.title,
            "artist": fixture.artist,
            "albumartist": fixture.album_artist,
            "album": fixture.album,
            "tracknumber": str(fixture.track_no or ""),
            "date": str(fixture.year or ""),
            "genre": fixture.genre,
        }
        if "musicbrainz" in fixture.features:
            values |= MUSICBRAINZ
        for key, value in values.items():
            if value:
                audio[key] = [value]
        audio.save()


def _make(folder: Path, number: int, fixture: Fixture) -> None:
    path = folder / fixture.path
    _encode(path, fixture, 220 + 40 * number)
    _tag(path, fixture)
    if "lrc" in fixture.features:
        path.with_suffix(".lrc").write_text(LRC, encoding="utf-8")
    if "mood" in fixture.features:
        path.with_suffix(".mood").write_bytes(bytes(i % 251 for i in range(3000)))


def make_fixtures(folder: Path, fixtures: list[Fixture] = FIXTURES) -> None:
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda item: _make(folder, *item), enumerate(fixtures)))


if __name__ == "__main__":
    match sys.argv[1:]:
        case ["--smoke", folder]:
            make_fixtures(Path(folder), FIXTURES + SMOKE)
        case [folder] if not folder.startswith("-"):
            make_fixtures(Path(folder))
        case _:
            sys.exit("usage: make_fixtures.py [--smoke] folder")
