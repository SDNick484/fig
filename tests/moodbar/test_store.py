"""Moodbar storage, the jobs that build them, and GET /api/moodbar/{trackId}."""

import os
import shutil
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from fig.config import Settings
from fig.db import Database
from fig.jobs import registry
from fig.jobs.queue import JobQueue
from fig.jobs.worker import JobContext, _run_job
from fig.moodbar import job, store
from fig.moodbar.features import features
from tests.factories import make_track

NOON = "Alex Band/First Light/02 Noon.flac"
GUST = "Sam Trio/Second Wind/02 Gust.m4a"
SIDECAR = bytes(range(30))


@pytest.fixture
def queue(db: Database) -> JobQueue:
    return JobQueue(db, retry_delays=())  # the first failure is final


@pytest.fixture
def builds(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """The files that were decoded, in order."""
    seen: list[Path] = []
    real = job.build_moodbar

    def counting(path: Path, sample_rate: int, pause: Callable[[], None]) -> bytes:
        seen.append(path)
        return real(path, sample_rate, pause)

    monkeypatch.setattr(job, "build_moodbar", counting)
    return seen


def add_track(
    db: Database, settings: Settings, library: Path, path: str = NOON, **columns: object
) -> int:
    target = settings.music_dir / path
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(library / path, target)
    with db.write() as conn:
        rate = 48000 if path == NOON else 44100
        return make_track(conn, path=path, **{"sample_rate": rate, **columns})


def work(
    queue: JobQueue, settings: Settings, pause: Callable[[], None] = lambda: None
) -> list[str]:
    """Run every job that is due, as the worker would. Returns their kinds."""
    kinds = []
    context = JobContext(queue.db, settings, pause)
    while claimed := queue.claim():
        kinds.append(claimed.kind)
        _run_job(queue, claimed, registry.HANDLERS, context)
    return kinds


def change(db: Database, track_id: int, **columns: object) -> None:
    with db.write() as conn:
        for column, value in columns.items():
            conn.execute(f"UPDATE tracks SET {column} = ? WHERE id = ?", (value, track_id))  # noqa: S608


def priority(queue: JobQueue, track_id: int) -> int:
    waiting = queue.get("moodbar", str(track_id))
    assert waiting is not None
    return waiting.priority


def test_a_request_adds_a_job_and_then_has_the_bytes(
    client: TestClient, db: Database, settings: Settings, library: Path, queue: JobQueue
) -> None:
    track = add_track(db, settings, library)
    answer = client.get(f"/api/moodbar/{track}")
    assert answer.status_code == 202
    assert answer.headers["retry-after"] == "3"
    assert answer.headers["cache-control"] == "no-store"
    assert answer.json() == {"status": "pending"}
    assert priority(queue, track) == 100

    assert work(queue, settings) == ["moodbar"]
    answer = client.get(f"/api/moodbar/{track}")
    assert answer.status_code == 200
    assert answer.headers["content-type"] == "application/octet-stream"
    assert answer.headers["cache-control"] == "private, no-cache"
    assert len(answer.content) == 3000
    etag = answer.headers["etag"]
    again = client.get(f"/api/moodbar/{track}", headers={"If-None-Match": etag})
    assert (again.status_code, again.content) == (304, b"")


def test_the_next_track_waits_at_a_lower_priority(
    client: TestClient, db: Database, settings: Settings, library: Path, queue: JobQueue
) -> None:
    track = add_track(db, settings, library)
    queue.add("moodbar", str(track))  # as the backfill does
    client.get(f"/api/moodbar/{track}?next=1")
    assert priority(queue, track) == 50
    client.get(f"/api/moodbar/{track}")
    assert priority(queue, track) == 100
    client.get(f"/api/moodbar/{track}?next=1")
    assert priority(queue, track) == 100


def test_polling_during_a_build_builds_once(
    client: TestClient,
    db: Database,
    settings: Settings,
    library: Path,
    queue: JobQueue,
    builds: list[Path],
) -> None:
    track = add_track(db, settings, library)
    client.get(f"/api/moodbar/{track}?next=1")
    polls = []

    def poll() -> None:
        polls.append(client.get(f"/api/moodbar/{track}").status_code)

    assert work(queue, settings, poll) == ["moodbar"]
    assert polls and set(polls) == {202}
    assert len(builds) == 1


def test_a_job_for_a_moodbar_that_is_there_does_nothing(
    db: Database, settings: Settings, library: Path, queue: JobQueue, builds: list[Path]
) -> None:
    track = add_track(db, settings, library)
    for _ in range(2):
        queue.add("moodbar", str(track))
        work(queue, settings)
    assert len(builds) == 1


def test_a_new_content_key_rebuilds(
    client: TestClient,
    db: Database,
    settings: Settings,
    library: Path,
    queue: JobQueue,
    builds: list[Path],
) -> None:
    track = add_track(db, settings, library)
    client.get(f"/api/moodbar/{track}")
    work(queue, settings)
    etag = client.get(f"/api/moodbar/{track}").headers["etag"]

    shutil.copy(library / "Alex Band/First Light/01 Morning.mp3", settings.music_dir / NOON)
    change(db, track, content_key="another", sample_rate=44100)
    stale = client.get(f"/api/moodbar/{track}", headers={"If-None-Match": etag})
    assert stale.status_code == 202  # the old one is not served
    work(queue, settings)
    fresh = client.get(f"/api/moodbar/{track}", headers={"If-None-Match": etag})
    assert fresh.status_code == 200
    assert fresh.headers["etag"] != etag
    assert len(builds) == 2


def test_asking_again_leaves_a_build_that_waits_for_its_retry_alone(
    client: TestClient, db: Database, settings: Settings, library: Path, builds: list[Path]
) -> None:
    queue = JobQueue(db, retry_delays=(60.0,))
    track = add_track(db, settings, library)
    (settings.music_dir / NOON).write_bytes(b"not audio")
    client.get(f"/api/moodbar/{track}?next=1")
    work(queue, settings)
    waiting = queue.get("moodbar", str(track))
    assert waiting is not None and (waiting.state, waiting.attempts) == ("queued", 1)

    # As a row on screen does, again and again.
    for _ in range(3):
        assert client.get(f"/api/moodbar/{track}?next=1").status_code == 202
    assert work(queue, settings) == []  # still not due
    assert queue.get("moodbar", str(track)) == waiting  # same delay, count, and priority
    assert len(builds) == 1


def test_a_failed_job_stays_failed_until_the_file_changes(
    client: TestClient,
    db: Database,
    settings: Settings,
    library: Path,
    queue: JobQueue,
    builds: list[Path],
) -> None:
    track = add_track(db, settings, library)
    (settings.music_dir / NOON).write_bytes(b"not audio")
    client.get(f"/api/moodbar/{track}")
    work(queue, settings)
    for suffix in ("", "?next=1", ""):
        answer = client.get(f"/api/moodbar/{track}{suffix}")
        assert answer.status_code == 404
        assert answer.json()["error"]["code"] == "no_moodbar"
    assert work(queue, settings) == []
    assert len(builds) == 1

    shutil.copy(library / NOON, settings.music_dir / NOON)
    change(db, track, content_key="another")
    assert client.get(f"/api/moodbar/{track}").status_code == 202
    work(queue, settings)
    assert client.get(f"/api/moodbar/{track}").status_code == 200


def test_unknown_and_missing_tracks(
    client: TestClient, db: Database, settings: Settings, library: Path, queue: JobQueue
) -> None:
    answer = client.get("/api/moodbar/99")
    assert answer.status_code == 404
    assert answer.json()["error"]["code"] == "unknown_track"

    track = add_track(db, settings, library, missing_since=5)
    assert client.get(f"/api/moodbar/{track}").json()["error"]["code"] == "no_moodbar"
    assert queue.get("moodbar", str(track)) is None

    change(db, track, missing_since=None)
    client.get(f"/api/moodbar/{track}")
    work(queue, settings)
    change(db, track, missing_since=5)
    assert client.get(f"/api/moodbar/{track}").status_code == 200  # what is stored stays


def test_a_track_too_short_for_a_moodbar(
    client: TestClient,
    db: Database,
    settings: Settings,
    library: Path,
    queue: JobQueue,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(job, "build_moodbar", lambda *args: b"")
    track = add_track(db, settings, library)
    client.get(f"/api/moodbar/{track}")
    work(queue, settings)
    assert client.get(f"/api/moodbar/{track}").status_code == 404
    assert queue.get("moodbar", str(track)) is None


@pytest.mark.parametrize("away", ["gone", "empty"])
def test_a_library_that_is_away_is_not_the_tracks_fault(
    db: Database, settings: Settings, library: Path, queue: JobQueue, away: str
) -> None:
    track = add_track(db, settings, library)
    shutil.rmtree(settings.music_dir)
    if away == "empty":  # a mount point without its share
        settings.music_dir.mkdir()
    queue.add("moodbar", str(track))
    queue.add("moodbar_backfill", "")
    work(queue, settings)
    for kind, key in (("moodbar", str(track)), ("moodbar_backfill", "")):
        waiting = queue.get(kind, key)
        assert waiting is not None
        assert (waiting.state, waiting.attempts) == ("queued", 0)


def test_a_library_that_goes_away_during_a_build(
    db: Database,
    settings: Settings,
    library: Path,
    queue: JobQueue,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def vanish(*args: object) -> bytes:
        shutil.rmtree(settings.music_dir)
        raise job.DecodeError("read error")

    monkeypatch.setattr(job, "build_moodbar", vanish)
    track = add_track(db, settings, library)
    queue.add("moodbar", str(track))
    work(queue, settings)
    waiting = queue.get("moodbar", str(track))
    assert waiting is not None
    assert (waiting.state, waiting.attempts) == ("queued", 0)


@pytest.mark.parametrize("name", [".02 Gust.mood", "02 Gust.mood"])
def test_a_sidecar_is_used_first(
    db: Database,
    settings: Settings,
    library: Path,
    queue: JobQueue,
    builds: list[Path],
    name: str,
) -> None:
    track = add_track(db, settings, library, GUST)
    sidecar = (settings.music_dir / GUST).parent / name
    sidecar.write_bytes(SIDECAR)
    before = sidecar.stat()
    queue.add("moodbar", str(track))
    work(queue, settings)
    assert stored(db, track) == SIDECAR
    assert builds == []
    after = sidecar.stat()
    assert (after.st_mtime_ns, sidecar.read_bytes()) == (before.st_mtime_ns, SIDECAR)


def stored(db: Database, track_id: int) -> bytes | None:
    with db.read() as conn:
        row = conn.execute("SELECT data FROM moodbars WHERE track_id = ?", (track_id,)).fetchone()
    return None if row is None else row["data"]


def test_the_hidden_sidecar_wins_and_links_inside_the_library_count(tmp_path: Path) -> None:
    root = tmp_path / "root"
    (root / "a").mkdir(parents=True)
    (root / "other").mkdir()
    (root / "other/x").write_bytes(b"abc")
    (root / "a/song.mood").write_bytes(b"def")
    assert store.read_sidecar(root, "a/song.flac") == b"def"
    (root / "a/.song.mood").symlink_to(root / "other/x")
    assert store.read_sidecar(root, "a/song.flac") == b"abc"


@pytest.mark.parametrize(
    "kind", ["empty", "not_a_multiple", "huge", "folder", "fifo", "outside", "loop"]
)
def test_an_unusable_sidecar_is_ignored(tmp_path: Path, kind: str) -> None:
    root = tmp_path / "root"
    root.mkdir()
    sidecar = root / "song.mood"
    if kind == "empty":
        sidecar.write_bytes(b"")
    elif kind == "not_a_multiple":
        sidecar.write_bytes(b"abcd")
    elif kind == "huge":
        sidecar.write_bytes(bytes(store.MOST_BYTES + 3))
    elif kind == "folder":
        sidecar.mkdir()
    elif kind == "fifo":
        os.mkfifo(sidecar)
    elif kind == "outside":
        (tmp_path / "secret").write_bytes(b"abc")
        sidecar.symlink_to(tmp_path / "secret")
    else:
        sidecar.symlink_to(sidecar)
    assert store.read_sidecar(root, "song.flac") is None


def test_a_link_out_of_the_library_is_not_decoded(
    db: Database, settings: Settings, library: Path, queue: JobQueue, builds: list[Path]
) -> None:
    (settings.music_dir / "here").mkdir()
    (settings.music_dir / "out.flac").symlink_to(library / NOON)
    with db.write() as conn:
        track = make_track(conn, path="out.flac", sample_rate=48000)
    queue.add("moodbar", str(track))
    work(queue, settings)
    assert builds == []
    failed = queue.get("moodbar", str(track))
    assert failed is not None and failed.state == "failed"


def test_an_unknown_sample_rate_is_read_from_the_file(
    db: Database, settings: Settings, library: Path, queue: JobQueue
) -> None:
    track = add_track(db, settings, library, sample_rate=None)
    queue.add("moodbar", str(track))
    work(queue, settings)
    assert len(stored(db, track) or b"") == 3000


def test_backfill_adds_50_at_a_time_until_none_remain(
    db: Database, settings: Settings, queue: JobQueue
) -> None:
    (settings.music_dir / "something").mkdir()
    with db.write() as conn:
        for _ in range(120):
            make_track(conn)  # no file, so every build fails for good
        make_track(conn, missing_since=5)

    queue.add("moodbar_backfill", "")
    kinds = work(queue, settings)
    batch = ["moodbar"] * 50
    assert kinds == [
        "moodbar_backfill", *batch, "moodbar_backfill", *batch, "moodbar_backfill",
        *["moodbar"] * 20,
    ]  # fmt: skip

    # After the next scan, the failed ones are left alone.
    queue.add("moodbar_backfill", "")
    assert work(queue, settings) == ["moodbar_backfill"]


def test_backfill_takes_a_changed_file_again(
    db: Database, settings: Settings, library: Path, queue: JobQueue
) -> None:
    good = add_track(db, settings, library)
    with db.write() as conn:
        bad = make_track(conn)
    queue.add("moodbar_backfill", "")
    work(queue, settings)
    change(db, good, content_key="new-good")
    change(db, bad, content_key="new-bad")
    queue.add("moodbar_backfill", "")
    assert work(queue, settings) == ["moodbar_backfill", "moodbar", "moodbar"]


def stored_features(db: Database, track_id: int) -> bytes | None:
    with db.read() as conn:
        row = conn.execute(
            "SELECT features FROM moodbars WHERE track_id = ?", (track_id,)
        ).fetchone()
    return None if row is None else row["features"]


def test_a_build_stores_the_features_and_a_changed_file_clears_them(
    db: Database, settings: Settings, library: Path, queue: JobQueue
) -> None:
    track = add_track(db, settings, library)
    queue.add("moodbar", str(track))
    work(queue, settings)
    assert stored_features(db, track) == features(stored(db, track) or b"")
    assert len(stored_features(db, track) or b"") == 64

    change(db, track, content_key="another")
    store.begin(db, track, "another")  # the rebuild of the changed file starts
    assert (stored(db, track), stored_features(db, track)) == (None, None)


def test_the_features_are_stored_in_the_same_write_as_the_data(db: Database) -> None:
    with db.write() as conn:
        track = make_track(conn)
        conn.execute(
            "CREATE TRIGGER together AFTER UPDATE OF data ON moodbars"
            " WHEN new.data IS NOT NULL AND new.features IS NULL"
            " BEGIN SELECT RAISE(ABORT, 'data without features'); END"
        )
    store.begin(db, track, "key")
    store.put(db, track, "key", SIDECAR)
    assert stored_features(db, track) == features(SIDECAR)


def test_backfill_fills_features_500_at_a_time_without_the_music(
    db: Database, settings: Settings, queue: JobQueue, builds: list[Path]
) -> None:
    """As on an install whose moodbars were all built before there were features."""
    with db.write() as conn:
        for number in range(1001):
            track = make_track(conn)
            data = b"" if number == 0 else SIDECAR  # the first is too short for one
            conn.execute(
                "INSERT INTO moodbars (track_id, content_key, data)"
                " SELECT id, content_key, ? FROM tracks WHERE id = ?",
                (data, track),
            )
        failed = make_track(conn)
        conn.execute(
            "INSERT INTO moodbars (track_id, content_key)"
            " SELECT id, content_key FROM tracks WHERE id = ?",
            (failed,),
        )
    filled = []

    def pause() -> None:  # between batches, so another connection sees what is committed
        with db.write() as conn:  # and can write
            filled.append(
                conn.execute("SELECT count(*) FROM moodbars WHERE features IS NOT NULL").fetchone()[
                    0
                ]
            )

    queue.add("moodbar_backfill", "")
    # The music folder is empty, as a library that is away. The fill does not need it.
    work(queue, settings, pause)
    assert filled == [500, 1000, 1001]
    assert builds == []
    with db.read() as conn:
        counts = dict(
            conn.execute("SELECT features, count(*) FROM moodbars GROUP BY features").fetchall()
        )
    assert counts == {None: 1, b"": 1, features(SIDECAR): 1000}


def test_a_scan_of_an_unchanged_library_fills_the_features(
    db: Database, settings: Settings, library: Path, queue: JobQueue, builds: list[Path]
) -> None:
    target = settings.music_dir / NOON
    target.parent.mkdir(parents=True)
    shutil.copy(library / NOON, target)
    queue.add("scan", "")
    work(queue, settings)
    with db.write() as conn:
        (track,) = conn.execute("SELECT id FROM tracks").fetchone()
        conn.execute("UPDATE moodbars SET features = NULL")  # as after an upgrade
    assert len(builds) == 1

    queue.add("scan", "")  # the server asks for one when it starts
    work(queue, settings)
    assert stored_features(db, track) == features(stored(db, track) or b"")
    assert len(builds) == 1
