# fig v1 Implementation Plan

> **For agentic workers:** This plan runs through the issue-queue skill: one task, one issue, one PR. Inside a task, use superpowers:test-driven-development. Steps use checkbox (`- [ ]`) syntax.

**Goal:** A self-hosted web music player with the Amarok 1.4 way of listening, for iPads, phones, and desktop browsers.

**Architecture:** A FastAPI server owns the read-only library, SQLite, and all caches. Each browser runs its own playlist, queue, and playback, and reports events to the server. One low-priority worker process does scanning, moodbars, and cover fetching.

**Tech stack:** Python 3.12+, FastAPI, SQLite, mutagen, ffmpeg, numpy, httpx, Pillow, PyJWT. TypeScript, Preact with signals, Vite, vitest, Playwright.

**Spec:** `docs/spec.md`, with formulas and constants in `docs/reference-survey.md`.

## What to review first

- 37 tasks. Task 1 runs alone. Nine tasks can start once it merges.
- You are needed four times: the repository and secret (Task 1), the iPad test (Task 23), the deployment (Task 35), and listening tests on real hardware (Task 37).
- The iPad test starts early, so a bad result is found before much depends on it.
- First playable version: Tasks 1 to 5, 7 to 12, 14 to 16, 22, 24 to 31, and 36.

## Global constraints

- License GPL-3.0-or-later. A ported file keeps the original copyright lines and names its source file and commit.
- Python 3.12 is the oldest supported version. No ORM. No component library. No new runtime dependency without saying why in the PR.
- The server never writes under `/music`. Everything it writes goes under `/data`.
- Public repository: no real host names, IP addresses, domains, or personal names in any file, commit, branch, or PR. Use `example.com`, 192.0.2.0/24, and Alex, Sam, or Jordan.
- PR text and docs use the Oxford comma, and no en dashes or em dashes.
- Tests need no network and no real library. Provider tests use recorded responses.
- Provider and tag text is rendered as text. `dangerouslySetInnerHTML` is a lint error.
- The home address is plain HTTP, so do not use browser features that need a secure context, such as `crypto.randomUUID`. Use `crypto.getRandomValues`.
- Nothing may depend on hover or right-click. Touch targets are at least 40 px high.
- Color tokens and font are those in spec 4.4. Fig purple marks only what is playing and the play button.

## Every task

Steps below list what is specific to the task. Each task also follows this order:

1. Write the listed tests, run them, and see them fail for the expected reason.
2. Implement until they pass.
3. Run `make check` (the whole gate). It must pass.
4. Add one line to `CHANGELOG.md`, and one to the README feature table if a user can see the change.
5. Commit, open one PR against `main`, and wait for green CI.

`CHANGELOG.md`, `README.md`, and the registries are append-only. They are not repeated in each task's file list.

## Shared contracts

Tasks on both sides of the API build to these, so neither waits for the other.

**HTTP rules**

- JSON uses camelCase. Times are Unix seconds, and lengths and positions are milliseconds.
- `X-Fig-Profile: <id>` names the profile. Every change also needs `X-Requested-With: XMLHttpRequest`, or it gets 403. The same header makes Access answer 401.
- Errors are `{"error": {"code": string, "message": string}}`.
- Middleware sets `request.state.via_tunnel: bool` and `request.state.access_email: str | None`. Code reading them treats a missing value as `False` and `None`.

**Types** (`web/src/api/types.ts`, and pydantic models of the same shape)

```ts
interface TrackStats { playCount: number; skipCount: number; score: number | null;
  rating: number | null;            // 0 to 10, in half stars
  firstPlayed: number | null; lastPlayed: number | null }
interface Track { id: number; title: string; artist: string; albumArtist: string;
  album: string; year: number | null; genre: string; composer: string;
  trackNo: number | null; discNo: number | null; lengthMs: number;
  codec: string; bitrate: number | null; missing: boolean; stats: TrackStats }
interface AlbumRef { album: string; albumArtist: string; year: number | null;
  trackCount: number; coverTrackId: number }
interface PlayEvent { id: string; trackId: number; kind: 'play' | 'skip';
  fraction: number; at: number }
interface Profile { id: number; name: string; color: string; settings: ProfileSettings }
interface ProfileSettings { moodbarStyle: 'normal' | 'angry' | 'frozen' | 'happy' | 'system' }
```

**Binary URLs:** `/api/covers/{trackId}?size=64|300|1000`, `/api/moodbar/{trackId}`, and the stream URLs in Task 14.

**Migration numbers:** 0001 core (Task 2), 0002 jobs (3), 0003 stats (11), 0004 playlists (12), 0005 covers (6), 0006 moodbars (16), 0007 provider cache (17), 0008 scans (5). Files after 0001 depend only on 0001, and may merge in any order.

## Review focus

Conditions the spec implies that are most likely to bite someone. Each has a test in the task named.

1. Part of the library is unreadable during a scan. Tracks under that folder must not be marked missing. (Task 5)
2. The same song is in the playlist twice. Queue, stop-after, and the playing mark must follow the row, not the track. (Task 25)
3. Two songs are tapped quickly while the first is still being converted. The last tap wins. (Task 28)
4. A file name is not valid UTF-8 or starts with a dash. It is scanned and played, or reported, and never stops the scan. (Tasks 5 and 14)
5. A song in a saved playlist is missing from the library. It is shown dimmed and skipped, and it is never dropped from the playlist. (Tasks 12 and 28)

---

## Foundation

### Task 1: Scaffold

Tier: standard. Builds on: none. Runs after: none. Needs the owner: before starting, create the repository. At the end, set the `PRIVACY_DENYLIST` secret.

**Creates:** `CLAUDE.md`, `LICENSE`, `README.md`, `CHANGELOG.md`, `Makefile`, `pyproject.toml`, `requirements.lock`, `.gitignore`, `.github/workflows/ci.yml`, `Dockerfile`, `scripts/make_fixtures.py`, `scripts/check_private.py`, `src/fig/{__init__,app,config,db}.py`, `src/fig/api/{registry,health}.py`, `src/fig/{jobs,providers}/registry.py`, `src/fig/migrations/`, `tests/{conftest,test_app,test_db,test_fixtures,test_check_private}.py`, `web/` (package files, Vite, eslint, vitest, `src/main.tsx`, `src/sidebar/registry.ts`, `src/context/registry.ts`, `src/api/types.ts`).

**Produces:**

```python
class Settings:            # from FIG_* environment variables
    music_dir: Path; data_dir: Path; allowed_hosts: list[str]
    scan_interval_minutes: int = 30; transcode_cache_mb: int = 1024
    providers_enabled: bool = True; wiki_language: str = "en"
    access_team_domain: str | None; access_audience: str | None
def create_app(settings: Settings) -> FastAPI
class Database:
    def __init__(self, path: Path) -> None
    def read(self) -> ContextManager[sqlite3.Connection]
    def write(self) -> ContextManager[sqlite3.Connection]   # BEGIN IMMEDIATE
def migrate(db: Database) -> list[str]                       # names applied
```

- [ ] `migrate` applies every unapplied file in number order, even one numbered below the latest applied, and is a no-op the second time. If the database exists and something is pending, it first copies it to `fig.db.bak` with SQLite's backup API. A failing migration rolls back and leaves its name unrecorded.
- [ ] Connections use WAL, foreign keys, and a 5 second busy timeout.
- [ ] `GET /api/health` returns version, `database: "ok"`, and `library: "ok" | "unavailable"`. It returns 200 with an unreadable library, and 503 only if the database fails.
- [ ] `make_fixtures.py` writes 1 to 4 second files into a given folder: MP3, FLAC, Ogg Vorbis, Opus, AAC, ALAC, WAV; one untagged; one MP3 with cover and `USLT`; a FLAC with MusicBrainz IDs; a three-track compilation with three artists; a track with `.lrc`; and one with `.mood`. A session fixture `library` provides the folder. Tests assert that `ffprobe` reads each one.
- [ ] `check_private.py` reads tracked files and exits 1 on a `PRIVACY_DENYLIST` word (whole word, any case) or an RFC 1918 address, printing `file:line` and never the match. Without the secret it checks addresses only and prints a notice. Test with a made-up list.
- [ ] CI runs `make check` on Python 3.12 and 3.14, builds the image, and starts it against an empty `/music` until health answers. The image is `python:3.12-alpine` with ffmpeg from apk, an unprivileged user, and the built frontend.
- [ ] `CLAUDE.md` carries the global constraints and the "Every task" list above.

### Task 2: Core schema and shared types

Tier: standard. Builds on: 1. Runs after: 1 merged, like every task below.

**Creates:** `src/fig/migrations/0001_core.sql`, `src/fig/library/types.py`, `src/fig/tracks.py`, `src/fig/api/{deps,models,tracks}.py`, `tests/factories.py`, `tests/test_tracks.py`.

**Produces:** tables `tracks` and `profiles`, and:

```python
@dataclass(frozen=True, slots=True)
class FileTags: ...        # one field per tag and technical column below
def require_profile(...) -> int            # FastAPI dependency; 400 without a valid header
def get_db(...) -> Database
def track_models(conn, ids: Sequence[int], profile_id: int) -> list[TrackModel]  # keeps order
def make_track(conn, **overrides) -> int   # tests/factories.py
def make_profile(conn, name="Alex") -> int
```

- [ ] `tracks` columns: `id`, `path` (unique), `directory`, `size`, `mtime_ns`, `content_key`, `added_at`, `missing_since`, `read_error`; `title`, `artist`, `album`, `album_artist`, `composer`, each with a `_sort` column; `genre` (the first one), `genres` (all, joined with `; `), `comment`, `track_no`, `disc_no`, `year`, `original_year`; `compilation_tag`, `compilation_detected`, `compilation_effective`, `effective_album_artist`, `effective_original_year`; `length_ms`, `codec`, `container`, `bitrate`, `sample_rate`, `bit_depth`, `channels`, `has_embedded_cover`; `mb_artist_id`, `mb_album_artist_id`, `mb_release_id`, `mb_release_group_id`, `mb_recording_id`.
- [ ] Text columns are `NOT NULL DEFAULT ''`, and unknown numbers are null. Index `directory`, `content_key`, `missing_since`, and each grouping column.
- [ ] `profiles`: `id`, `name` (unique, any case), `color`, `email` (unique or null), `settings` (JSON), `created_at`.
- [ ] `GET /api/tracks?ids=3,1` returns tracks in the order asked, includes missing ones with `missing: true`, leaves out unknown IDs, and refuses more than 500 with 400. Until Task 11, stats are zeros and nulls.

### Task 3: Job queue and worker

Tier: heavy. Builds on: 1.

**Creates:** `src/fig/migrations/0002_jobs.sql`, `src/fig/jobs/{queue,worker}.py`, `tests/jobs/`. **Edits:** `src/fig/app.py` (start and stop the worker).

**Produces:**

```python
class JobQueue:
    def add(self, kind: str, key: str, priority: int = 0) -> None  # same kind+key: keeps the higher priority
class JobContext:
    db: Database; settings: Settings
    def yield_to_foreground(self) -> None   # blocks while a transcode runs
Handler = Callable[[JobContext, str], None]
def foreground() -> ContextManager[None]    # held by the web process during a transcode
class RetryLater(Exception): seconds: float
```

- [ ] One child process runs one job at a time, highest priority first and then oldest, at nice 19 and idle I/O priority where the system allows.
- [ ] Pausing is cooperative, through a shared event. Never stop the process with a signal, because it may hold a database lock.
- [ ] A failing job is retried after 1, 10, and 60 minutes, then marked failed with its error. `RetryLater` does not count as a failure. A job running for over 15 minutes is stopped and counts as one.
- [ ] A crashed worker restarts, and its interrupted job runs again. Test by killing it during a job. Stopping the app leaves no child process.

## Library

### Task 4: Tag reader

Tier: standard. Builds on: 2.

**Creates:** `src/fig/library/tags.py`, `tests/library/test_tags.py`.

**Produces:** `read_tags(path: Path) -> FileTags`, `read_embedded_cover(path: Path) -> bytes | None`, `read_embedded_lyrics(path: Path) -> list[str]` (best first), `class UnreadableFile(Exception)`, `AUDIO_EXTENSIONS: frozenset[str]`.

- [ ] Every fixture format returns the expected title, artist, album, length within 50 ms, codec, and sample rate. Codec names: `mp3`, `aac`, `alac`, `flac`, `vorbis`, `opus`, `wav`, or mutagen's own name.
- [ ] Untagged file: title is the file name without extension, and other text is empty.
- [ ] `3/12` gives track 3. `1997-05-21` gives year 1997. Unparsable numbers give null.
- [ ] Fallbacks: `effective_album_artist` is album artist, or artist. `effective_original_year` is original year, or year.
- [ ] MusicBrainz IDs are read from ID3 `TXXX` and `UFID`, Vorbis comments, and MP4 freeform atoms.
- [ ] Lyrics come from `USLT`, `SYLT` (as LRC text), `LYRICS`, `UNSYNCEDLYRICS`, `SYNCEDLYRICS`, and MP4 `©lyr`, with LRC text first.
- [ ] A truncated file raises `UnreadableFile`, never a mutagen exception.

### Task 5: Library scanner

Tier: heavy. Builds on: 3, 4.

**Creates:** `src/fig/migrations/0008_scans.sql`, `src/fig/library/{scanner,identity,compilations}.py`, `src/fig/api/library.py`, `tests/library/test_{scanner,identity,compilations}.py`.

**Produces:** `scan(ctx: JobContext) -> ScanResult` (added, changed, moved, missing, errors), `content_key(path: Path, size: int) -> str`, job kind `scan`, `GET /api/library/status`, and `POST /api/library/scan`.

- [ ] Order: walk and stat everything, then compare, then read new and changed files, then match moves, then mark missing, then recompute compilations. Commit every 200 files.
- [ ] A file is changed if its size or mtime differs, even when the folder's mtime does not. Test by rewriting a tag in place and restoring the folder's mtime.
- [ ] Root missing, unreadable, or with no audio while the database has tracks: nothing changes and the status is `unavailable`.
- [ ] A folder that fails to list: its tracks are left alone, and the error is in the status. (Review focus 1)
- [ ] A name that is not valid UTF-8 is counted as an error and the scan continues. A name starting with `-` is scanned normally. (Review focus 4)
- [ ] `content_key` is BLAKE2b of the size plus the first and last 64 KiB. A new path takes over a missing track when exactly one has that key, or else exactly one has the same artist, album, title, and track number with a length within 2 seconds. Tests: a renamed folder keeps IDs, two identical files never merge, and a moved and retagged file with an ambiguous match becomes a new track.
- [ ] A returning file clears `missing_since` and keeps its ID.
- [ ] A compilation is an album in one directory with more than one effective album artist, or a set tag. An empty album name is never a compilation.
- [ ] Scans run at startup, on the interval, and on request, never two at once. A second scan of 15,000 unchanged rows opens no files.

### Task 6: Local covers

Tier: standard. Builds on: 4.

**Creates:** `src/fig/migrations/0005_covers.sql`, `src/fig/covers/{store,local}.py`, `src/fig/api/covers.py`, `tests/covers/`.

**Produces:** `CoverStore.put(data: bytes) -> str` (hash), `CoverStore.path(hash: str, size: int) -> Path`, `cover_for(conn, store, track_id) -> str | None`, `set_cover(conn, track_id, hash, source)`, and `GET /api/covers/{trackId}`.

- [ ] Order: embedded, then a folder image whose name contains `front`, `cover`, `folder`, or `album` in that order, then the largest image in the folder.
- [ ] Stored as JPEG at up to 1000, 300, and 64 px, never enlarged. The same image is stored once.
- [ ] A broken image, or one over 50 megapixels, is ignored and the next source is tried.
- [ ] No cover gives 404 with `Cache-Control: no-store`. A cover has an ETag and `private, max-age=86400`.

### Task 7: Filter language

Tier: standard. Builds on: 2. Port of `src/filterparser/filterparser.cpp` (Strawberry).

**Creates:** `src/fig/collection/{filter_parser,filter_sql}.py`, `tests/collection/test_filter.py`.

**Produces:** `parse_filter(text: str) -> Node` and `compile_filter(node: Node, profile_id: int) -> tuple[str, list[object]]`, a WHERE clause using aliases `t` (tracks) and `s` (stats, left joined).

- [ ] Columns: `title`, `artist`, `album`, `albumartist`, `composer`, `genre`, `comment`, `filename`, `year`, `originalyear`, `track`, `disc`, `length`, `bitrate`, `samplerate`, `playcount`, `skipcount`, `score`, and `rating` (typed as 0 to 5 stars).
- [ ] Parsing cases: `a b` is AND; `a OR b`; `(a OR b) -c`; `"two words"`; `year:>=1990`; `length:<4:00`; `rating:>3`; `re:zero` is plain text; `blink-182` is one word; `foo OR`, `-`, `(`, `year:`, and `"open` never fail and ignore the unfinished part.
- [ ] Bare words match title, artist, album, album artist, composer, or genre, ignoring case, including `É` and `é`. Register a `fold` SQL function for this.
- [ ] Values are always bound. Test `%`, `_`, `'`, and `"` as literal characters.
- [ ] Nesting deeper than 50 or text over 1000 characters is treated as plain text.

### Task 8: Collection browsing API

Tier: standard. Builds on: 7.

**Creates:** `src/fig/collection/browse.py`, `src/fig/api/collection.py`, `tests/collection/test_browse.py`.

**Produces:**

```text
GET /api/collection?group=albumArtist,album&path=["Band"]&filter=...
  -> { nodes: [{ key, label, divider, trackCount, coverTrackId | null }] }   above the last level
  -> { tracks: Track[] }                                                     at the last level
GET /api/collection/track-ids?group=...&path=...&filter=...  -> { ids: number[] }
```

- [ ] Groups: `albumArtist`, `artist`, `album`, `yearAlbum`, `year`, `genre`, `composer`; one to three, without repeats, or 400.
- [ ] Compilations appear once under Various Artists when grouping by album artist. Empty values are labeled Unknown.
- [ ] Sorting ignores case and a leading `The`, `A`, or `An`. The divider is the first letter, `0-9`, or `#`. Tracks sort by disc, track number, then title.
- [ ] Two albums of the same name by different album artists stay separate.
- [ ] Missing tracks are left out. `track-ids` returns the order shown on screen.
- [ ] With 15,000 generated tracks, each call takes under 1 second in CI.

## Listeners

### Task 9: Request security and Access

Tier: heavy. Builds on: 2.

**Creates:** `src/fig/security/{access,middleware}.py`, `tests/security/`. **Edits:** `src/fig/app.py` (install the middleware).

**Produces:** the two `request.state` values in Shared contracts, and `verify_access_token(token: str, settings: Settings, keys: KeySource) -> str` (email).

- [ ] Any header starting with `cf-` or `cdn-loop` makes a request a tunnel request. It needs a valid `Cf-Access-Jwt-Assertion`, or it gets 403. Test each: no token, expired, wrong audience, wrong issuer, wrong key, algorithm `none`, and Access settings missing.
- [ ] No such header: local, with no email. A plain `Cf-Access-Authenticated-User-Email` header is never believed.
- [ ] Keys come from the team's certificate URL, are cached for an hour, and are fetched again at most once a minute for an unknown key ID.
- [ ] A `Host` outside `allowed_hosts` gets 400. A change without `X-Requested-With: XMLHttpRequest` gets 403. Health is exempt from the host rule only for loopback.
- [ ] Responses carry a content security policy allowing only the app's own origin plus `blob:` media, and `nosniff`.

### Task 10: Profiles API

Tier: fast. Builds on: 9.

**Creates:** `src/fig/profiles.py`, `src/fig/api/profiles.py`, `tests/test_profiles.py`.

- [ ] `GET /api/profiles` returns `{ profiles: Profile[], suggestedId: number | null }`, where the suggestion matches the Access email in any case. Emails are never returned to a client.
- [ ] `POST`, `PATCH`, and `DELETE /api/profiles/{id}`. Names are 1 to 40 characters and unique. Deleting needs `?confirm=<name>` and removes that profile's data.
- [ ] Email is set with `PATCH`, and only from a local request.
- [ ] Unknown settings keys are refused, and a missing one takes its default (`moodbarStyle: "normal"`).

### Task 11: Statistics and context API

Tier: standard. Builds on: 2. Score is ported from `src/library/librarybackend.cpp` (Clementine).

**Creates:** `src/fig/migrations/0003_stats.sql`, `src/fig/stats/{score,events}.py`, `src/fig/context_music.py`, `src/fig/api/{stats,context}.py`, `tests/stats/`. **Edits:** `src/fig/tracks.py` (real stats).

**Produces:** `new_score(score: float, plays: int, skips: int, fraction: float) -> float`, tables `stats(profile_id, track_id, ...)` and `plays`, and the endpoints below.

- [ ] `new_score(0, 0, 0, 1.0) == 50`; `new_score(50, 1, 0, 1.0) == 75`; `new_score(75, 2, 0, 0.2) == pytest.approx(56.667, abs=0.001)`; and `new_score(0, 0, 3, 0.1) == 5`.
- [ ] `POST /api/events` takes up to 200 `PlayEvent`s and returns the accepted IDs. A repeated ID changes nothing. Unknown tracks are accepted and dropped, so a client never gets stuck. A time in the future is stored as now.
- [ ] Late events apply in the order they arrive. `firstPlayed` and `lastPlayed` use the event time.
- [ ] `PUT /api/tracks/{id}/rating` takes 0 to 10 or null, and leaves the score alone.
- [ ] Two profiles never affect each other.
- [ ] `GET /api/context/{trackId}` returns `favorites` (10 at most, by score, rating, then play count, only tracks with a play or rating) and `albums` (others by the album artist, newest first). For a compilation it uses the track's artist.
- [ ] `GET /api/context/home` returns `recent` (10 tracks), `newest` (8 albums), and `favorites` (8 albums by average score, with at least 3 played tracks).

### Task 12: Saved playlists and device state API

Tier: standard. Builds on: 2.

**Creates:** `src/fig/migrations/0004_playlists.sql`, `src/fig/playlists.py`, `src/fig/api/{playlists,device}.py`, `tests/test_{playlists,device}.py`.

**Produces:**

```text
GET    /api/playlists            -> { playlists: [{ id, name, kind, revision, trackCount }] }
POST   /api/playlists            { name, trackIds } -> { id, revision }
GET    /api/playlists/{id}       -> { id, name, kind, revision, trackIds }
PUT    /api/playlists/{id}       { trackIds, baseRevision, force? } -> { revision } or 409
PATCH  /api/playlists/{id}       { name?, position? }
DELETE /api/playlists/{id}
GET, PUT /api/device/state       opaque JSON per device and profile, up to 1 MB
```

- [ ] A stale `baseRevision` gives 409 with the current revision, and `force: true` replaces it.
- [ ] Another profile's playlist gives 404.
- [ ] Missing tracks stay in `trackIds`. (Review focus 5)
- [ ] The same track may appear twice, and order is kept. The limit is 10,000 tracks.
- [ ] The device cookie `fig_device` is random, set by the server, `HttpOnly`, `SameSite=Lax`, and lasts 400 days. State unused for a year is removed.

### Task 13: Smart playlists

Tier: standard. Builds on: 11, 12. Port of `src/smartplaylists/smartplaylistsearchterm.cpp` (Strawberry).

**Creates:** `src/fig/smart/{rules,sql,defaults}.py`, `src/fig/api/smart.py`, `tests/smart/`. **Edits:** `src/fig/profiles.py` if merged, to add defaults for a new profile.

**Produces:** `Rules = { match: "all" | "any" | "everything", terms: [{ field, op, value, value2? }], sort: { field, descending } | "random", limit: number | null }`, and `POST /api/smart/preview`, `POST /api/smart`, `PUT /api/smart/{id}`, and `GET /api/smart/{id}/tracks`.

- [ ] Operators by type. Text: contains, not contains, starts with, ends with, equals, not equals, empty, not empty. Number: equals, not equals, greater, less. Date: in the last, not in the last, between, in hours, days, weeks, months, or years. A mismatch gets 400.
- [ ] Five defaults per profile: Favorite tracks (score), Most played, Never played (random), Last played, and Newest tracks, 50 tracks each. Profiles that already exist get them at the next start, once, so a deleted one stays deleted.
- [ ] Never-played tracks match `playCount equals 0`, although they have no stats row.
- [ ] Results are stable: equal values sort by track ID.

## Playback on the server

### Task 14: Streaming and transcoding

Tier: heavy. Builds on: 2, 3.

**Creates:** `src/fig/stream/{choose,transcode,cache}.py`, `src/fig/api/stream.py`, `tests/stream/`.

**Produces:**

```text
POST /api/stream/{id}/prepare  { playable: string[], quality: "auto" | "original" | "smaller", next: boolean }
  -> { status: "ready", url, mime, bytes }
   | { status: "pending", retryAfterMs: 500 }
   | { status: "failed", message }
GET  /api/stream/{id}/original
GET  /api/stream/{id}/aac-160
```

- [ ] `playable` uses the codec names from Task 4. An unknown codec is always transcoded.
- [ ] `auto` is `smaller` when `via_tunnel` is true, and `original` otherwise. `smaller` keeps a playable lossy original at or below 192 kbps. Test every combination of quality, codec, and playable.
- [ ] Range requests return 206 with the right `Content-Range`, for the first bytes, a middle part, an open end, and a suffix. A bad range gets 416.
- [ ] ffmpeg: `-nostdin -v error -protocol_whitelist file -i file:<path> -map 0:a:0 -map_metadata -1 -c:a aac -b:a 160k -movflags +faststart -f ipod`, at most 48 kHz and 2 channels, to a temporary name that is renamed when complete. Limit: 10 minutes.
- [ ] One transcode at a time, inside `foreground()`. A track asked for by `prepare` with `next: false` goes ahead of ones with `next: true`. The same track asked for twice runs once.
- [ ] The cache key includes the file's size and mtime, so a changed file is converted again. The oldest used files are dropped above the limit, never one served in the last 10 minutes. Leftover temporary files are removed at startup.
- [ ] The resolved path must be inside the library root, including through links. A missing file gives 404. A name starting with `-` plays. (Review focus 4)
- [ ] Audio has `Cache-Control: private, max-age=3600`.

### Task 15: Moodbar builder

Tier: heavy. Builds on: 1. Port of `src/moodbar/moodbarbuilder.cpp` and `src/engine/gstfastspectrum.cpp` (Strawberry).

**Creates:** `src/fig/moodbar/{builder,decode}.py`, `tests/moodbar/{reference.py,test_builder.py}`.

**Produces:** `build_moodbar(path: Path, sample_rate: int, pause: Callable[[], None] = ...) -> bytes`, returning 3000 bytes, or `b""` when there is less than one interval.

- [ ] `tests/moodbar/reference.py` is a literal, slow translation of the C++ loops, including the integer arithmetic of `BandFrequency` and the interval rounding for rates not divisible by 10. The numpy version must give the same bytes for noise, a sweep, silence, a constant tone, and a two-part signal, at 8000, 11025, 22050, 44100, 48000, and 96000 Hz.
- [ ] Each 100 ms interval starts fresh: whole blocks of 254 samples from its start are transformed and averaged, and leftover samples are ignored.
- [ ] A bass-only signal is mostly red in its loud part, and a treble-only one mostly blue.
- [ ] Decoding streams mono 32-bit floats at the file's own rate, 10 seconds at a time, calling `pause()` between blocks. A generated 60 minute file uses under 150 MB.
- [ ] A decoding error raises, so a half-decoded track never gives a moodbar.

### Task 16: Moodbar storage and jobs

Tier: fast. Builds on: 2, 3, 15.

**Creates:** `src/fig/migrations/0006_moodbars.sql`, `src/fig/moodbar/{store,job}.py`, `src/fig/api/moodbar.py`, `tests/moodbar/test_store.py`.

- [ ] `GET /api/moodbar/{trackId}` returns the bytes, or 202 with `Retry-After: 3` after adding a job at priority 100. With `?next=1` the priority is 50. A failed one gives 404.
- [ ] A sidecar `.<name>.mood` or `<name>.mood` is used first when its length is a non-zero multiple of 3.
- [ ] A backfill job adds tracks without a moodbar at priority 0, 50 at a time, after each scan.
- [ ] Changing the audio (new `content_key`) rebuilds it. A retag alone also changes the key, and that is accepted.

## Providers

### Task 17: Provider interface and cache

Tier: standard. Builds on: 2.

**Creates:** `src/fig/migrations/0007_provider_cache.sql`, `src/fig/providers/{base,cache,http,service}.py`, `tests/providers/`.

**Produces:**

```python
@dataclass(frozen=True)
class TrackQuery: track_id, title, artist, album, album_artist, year, length_ms, mb_* ids
@dataclass(frozen=True)
class LyricsPayload: plain: str; lrc: str | None; instrumental: bool; source: str
@dataclass(frozen=True)
class WikiPayload: title: str; extract: str; url: str; thumbnail: str | None; source: str
@dataclass(frozen=True)
class CoverPayload: data: bytes; source: str
Result = Found[T] | NotFound | TryLater          # TryLater.seconds: float
class Provider(Protocol[T]):
    name: str; kind: str; min_interval: float    # seconds between requests
    def cache_key(self, q: TrackQuery) -> str
    def fetch(self, q: TrackQuery, http: ProviderHttp) -> Result
def lookup(kind: str, q: TrackQuery) -> Result   # registry order, cached
```

- [ ] Found is cached without expiry, not found for 30 days, and `TryLater` never. Cover bytes are not put in the cache table.
- [ ] 429 and 503 give `TryLater` using `Retry-After`, as seconds or a date, and 60 seconds without one. Until then the provider makes no request at all.
- [ ] Timeouts are 5 seconds to connect and 10 to read. Bodies over 10 MB are dropped. Redirects are followed only over HTTPS.
- [ ] The User-Agent is `fig/<version> (https://github.com/SDNick484/fig)`. No other identifying header is sent.
- [ ] With `providers_enabled` false, `lookup` returns cached results or `NotFound` and makes no request.
- [ ] Two lookups for the same key at once make one request.

### Task 18: Lyrics service and local lyrics

Tier: standard. Builds on: 4, 17. LRC parsing is a port of `src/utilities/lrcutils.cpp` (Strawberry).

**Creates:** `src/fig/lyrics/{lrc,local,service}.py`, `src/fig/api/lyrics.py`, `tests/lyrics/`.

**Produces:** `parse_lrc(text: str) -> list[LrcLine] | None` and `GET /api/lyrics/{trackId}` returning `{ status: "found" | "none" | "later", instrumental, plain, lines: [{ ms, text }] | null, source }`.

- [ ] Several timestamps on one line, `[offset:+500]` moving lines earlier, 1 to 3 fraction digits, CRLF, a byte order mark, and metadata tags. Text without timestamps returns `None`. Expansion is limited to 1 MB.
- [ ] Order: synced local (tag, then `.lrc`), plain local (tag, then `.txt`), then providers. Extensions match in any case. Files over 1 MB are ignored, and text that is not UTF-8 is read as Latin-1.

### Task 19: LRCLIB provider

Tier: fast. Builds on: 18. Port of `src/songinfo/lyricsfetcher.cpp` (Clementine).

**Creates:** `src/fig/providers/lrclib.py`, `tests/providers/test_lrclib.py`, and recorded responses.

- [ ] `/api/get` with artist, title, album, and length in whole seconds. After a 404, `/api/search` with artist and title, accepting only equal names after normalizing, within 10 seconds, closest first.
- [ ] `instrumental: true` is `Found`. Unusable `syncedLyrics` is dropped and `plainLyrics` kept. No artist or no title makes no request.

### Task 20: Wiki provider

Tier: standard. Builds on: 6, 17.

**Creates:** `src/fig/providers/{wikidata,wikipedia}.py`, `src/fig/api/wiki.py`, `tests/providers/test_wiki.py`, and recorded responses.

**Produces:** `GET /api/wiki/{trackId}?about=artist|album|title` returning `{ status, title, extract, url, thumbnailUrl | null, source }`.

- [ ] With an ID: search Wikidata for `haswbstatement:P434=<artist id>` or `P436=<release group id>`, read the sitelink for the configured language, and fetch its summary.
- [ ] Without one, or for a title: search Wikipedia for the name and artist. Accept an album or title only if the extract contains the artist, ignoring case. Accept an artist only if the page title equals the name apart from a bracketed suffix. Refuse disambiguation pages.
- [ ] Compilations use the track's artist. An empty album makes no request.
- [ ] The summary call is one function, `fetch_summary(title, lang, http)`, and nothing else knows its URL.
- [ ] The thumbnail is stored through `CoverStore`, so browsers never contact Wikimedia for it.

### Task 21: Cover Art Archive provider

Tier: fast. Builds on: 3, 6, 17.

**Creates:** `src/fig/providers/cover_art_archive.py`, `src/fig/covers/fetch_job.py`, `tests/providers/test_cover_art_archive.py`. **Edits:** `src/fig/api/covers.py` (add a job when there is no cover).

- [ ] `release/{id}/front-1200`, then `release-group/{id}/front-1200`. Without IDs, a MusicBrainz release group search must match artist and album exactly after normalizing. At most one MusicBrainz request a second.
- [ ] One job per album, not per track. All its tracks get the cover. A cover the owner adds to the folder later wins over a fetched one.

## Frontend

### Task 22: Frontend shell

Tier: standard. Builds on: 1.

**Creates:** `web/src/{App,theme.css}`, `web/src/api/client.ts`, `web/src/layout/{Wide,Phone,Splitter,LoginBanner}.tsx`, `web/src/ui/{VirtualList,Menu,Stars,Toast}.tsx`, `web/src/player/commands.ts`, and tests.

**Produces:**

```ts
interface PaneTab { id: string; label: string; component: ComponentType }   // both registries
function api<T>(path: string, init?: { method?: string; body?: unknown }): Promise<T>
const profileId: Signal<number | null>; const loginNeeded: Signal<boolean>
interface LoadedFrom { playlistId: number; name: string; revision: number }
interface PlayerCommands { append(ids: number[]): void; queue(ids: number[]): void;
  playNow(ids: number[]): void; replace(ids: number[], from?: LoadedFrom): void;
  seek(ms: number): void; togglePlay(): void }
const commands: { current: PlayerCommands }        // does nothing until Task 28
interface DeviceSettings { quality: 'auto' | 'original' | 'smaller'; shared: boolean; lastPlayedAt: number | null }
const deviceSettings: Signal<DeviceSettings>       // kept in browser storage
const nowPlaying: Signal<{ trackId: number; positionMs: number; playing: boolean } | null>
```

- [ ] 1000 px and wider: a 46 px tab strip, a 370 px sidebar that can be dragged from 280 to 560 px, and the playlist. 600 to 999 px: a 300 px sidebar. Below 600 px: one pane with Context, Collection, and Playlist in a bottom bar.
- [ ] `api` adds both headers, turns errors into `ApiError { code, status }`, and sets `loginNeeded` on 401 or when the response is a redirect to another origin or HTML.
- [ ] `VirtualList` renders only rows near the screen with 10,000 items, and keeps focus when scrolling with the keyboard.
- [ ] `Menu` opens from a button, closes on Escape or an outside tap, and returns focus.
- [ ] Tab strips work with arrow keys and have the right roles.

### Task 23: Playback lab page

Tier: fast. Builds on: 1. Needs the owner: at the end, run it on a real iPad and iPhone and paste the results into the issue.

**Creates:** `web/lab/playback.{html,ts}`, `src/fig/api/lab.py`, `docs/playback-lab.md`. **Edits:** `web/vite.config.ts` (second page).

- [ ] The server generates three 20 second tones with ffmpeg at startup into the cache. The page needs no library and no profile.
- [ ] Buttons for five cases, each playing three tracks in a row: one element changing its source; the same from a downloaded blob; the same with the network turned off after the first download; two elements alternating; and Media Session buttons.
- [ ] Each writes a timed log that survives the lock screen: source changes, `play()` results, `stalled`, visibility, and the gap measured at each change. "Copy results" gives plain text with the browser version.
- [ ] `docs/playback-lab.md` says what to tap, when to lock, and what each result decides. Task 24 needs case 2, and Task 37 needs case 4.

### Task 24: Player engine

Tier: heavy. Builds on: 1.

**Creates:** `web/src/player/{engine,preload,playable}.ts`, and tests with a fake audio element.

**Produces:**

```ts
interface Source { trackId: number; rowKey: string; url: string; mime: string; bytes: number }
type Status = 'idle' | 'loading' | 'playing' | 'paused' | 'stalled' | 'failed'
interface Engine {
  state: ReadonlySignal<{ rowKey: string | null; status: Status; positionMs: number; durationMs: number }>;
  load(source: Source, options: { autoplay: boolean; startMs?: number }): void;
  setNext(source: Source | null): void;      // downloads it, and plays it when the current one ends
  play(): void; pause(): void; seek(ms: number): void;
  onAdvance(callback: (rowKey: string) => void): void;   // moved to the next one by itself
  onEnd(callback: () => void): void;                     // ended with no next
  onUndecodable(callback: (source: Source) => void): void }
function playableCodecs(): string[]
```

- [ ] One audio element for the life of the page. At `ended` with a next source, the source changes and `play()` is called in the same event handler, with nothing awaited, or iOS may refuse it.
- [ ] `setNext` downloads the whole file up to 100 MB and plays from a blob URL. If it is larger or not finished, it plays from the network URL. A replaced download is aborted, and every blob URL is released.
- [ ] A network failure retries at the same position after 1, 2, 4, 8, and 15 seconds, then `failed`. A decode error calls `onUndecodable` once and does not retry.
- [ ] `play()` refused by the browser gives `paused`, not `failed`.

### Task 25: Working playlist and play order

Tier: standard. Builds on: 1.

**Creates:** `web/src/playlist/{working,order,undo}.ts`, and tests.

**Produces:**

```ts
interface Row { key: string; trackId: number }
interface Working { rows: Row[]; order: string[]; current: string | null; queue: string[];
  stopAfter: string | null; repeat: 'off' | 'track' | 'album' | 'playlist';
  shuffle: 'off' | 'tracks' | 'albums'; history: string[]; loadedFrom: LoadedFrom | null; savedIds: number[] }
type Action = append | insertAfterCurrent | replace | remove | move | sort | clear
  | toggleQueue | setStopAfter | setRepeat | setShuffle | setCurrent
function apply(w: Working, a: Action, info: TrackLookup, random: () => number): Working
function peekNext(w: Working, info: TrackLookup, reason: 'ended' | 'button'): string | null
function previous(w: Working, positionMs: number): { row: string; restart: boolean } | null
function isChanged(w: Working): boolean
class Undo { push(w: Working): void; undo(): Working | null }     // 20 steps
```

- [ ] Next: queue, then order, then repeat. Repeat track applies when a track ends, not to the Next button. Missing tracks are skipped, and if all are missing the answer is null.
- [ ] Stop-after returns null when that row ends, and clears once used. The Next button ignores it.
- [ ] Shuffle puts the current row first and never changes `rows`. Added rows land after the current one. Album shuffle keeps album order inside each album. Repeating a shuffled playlist shuffles again.
- [ ] `previous` restarts above 5 seconds, and otherwise follows history, skipping removed rows.
- [ ] The same track twice: queue, stop-after, and current affect one row. (Review focus 2)
- [ ] Removing the current row keeps the place in the order. Undo restores rows but does not change what is playing.
- [ ] Sorting is stable and reorders `rows`. `isChanged` compares track IDs in order with `savedIds`.

### Task 26: Listen tracking, outbox, and state sync

Tier: standard. Builds on: 1.

**Creates:** `web/src/listening/{tracker,outbox,deviceState}.ts`, and tests with a fake clock.

**Produces:** `ListenTracker { start(trackId, lengthMs), tick(positionMs, playing), ended(), leave(positionMs) }` emitting `PlayEvent`, `Outbox.add(event)`, and `DeviceState.load(profileId)` and `.save(profileId, state)`.

- [ ] Counts at half the length, between 31 seconds and 4 minutes, of time heard. 60 second track: 31 s. 200 second: 100 s. 20 minute: 240 s. A 20 second track counts when it ends.
- [ ] Position jumps are not listening: seeking to 90 percent and hearing the end does not count a 5 minute song. Pausing stops the clock. A tick gap over 2 seconds adds at most the real time passed, so background throttling loses nothing.
- [ ] Skip: not yet counted, more than 5 seconds heard, and more than 5 seconds left. `fraction` is position divided by length. One event at most per listen, and repeating the track starts a new one.
- [ ] Uses the length the browser reports when it differs from the tag.
- [ ] The outbox survives a reload, sends in batches of 50 with growing delays up to 5 minutes and when the page becomes visible, and drops only accepted IDs. Events keep the profile that made them.
- [ ] State is saved in browser storage at once and on the server at most every 10 seconds. Loading prefers browser storage and falls back to the server. Damaged state gives an empty playlist, not an error.

### Task 27: Moodbar renderer and seek slider

Tier: standard. Builds on: 22. Port of `src/moodbar/moodbarrenderer.cpp` (Strawberry).

**Creates:** `web/src/moodbar/{colors,draw,fetch}.ts`, `web/src/moodbar/SeekBar.tsx`, and tests.

**Produces:** `moodColors(data: Uint8Array, style: MoodbarStyle, highlight: Rgb): Rgb[]`, `drawMoodbar(canvas, colors)`, and `<SeekBar trackId lengthMs positionMs onSeek />`.

- [ ] The five styles use the survey's table and Qt's integer rounding for hue, saturation, and value. Tests use values worked out by hand for a 720 sample input. Gray has hue 0. System uses the bar color `#4470a8`.
- [ ] Any length divisible by 3 works, including 501 bytes.
- [ ] Shows a plain blue bar until the data arrives, polling on 202 for the current track only. Colors are cached by track and style, and the canvas is sharp on high density screens.
- [ ] Dragging shows the target time and seeks on release. Arrow keys move 5 seconds, and it has a slider role with a spoken time. The page does not scroll during a drag.

### Task 28: Player store and player bar

Tier: heavy. Builds on: 22, 24, 25, 26, 27.

**Creates:** `web/src/player/{store,mediaSession}.ts`, `web/src/player/PlayerBar.tsx`, and tests. **Edits:** `web/src/App.tsx`.

**Produces:** `player: { working: Signal<Working>; dispatch(a: Action): void; undo(): void; playRow(key: string): void; next(): void; previous(): void }`, and a real `commands.current`.

- [ ] After every change to the playlist, queue, or modes, the next row is worked out again and prepared with `next: true`, and `setNext` follows. Only the latest answer is used.
- [ ] Tapping two rows quickly plays the second, even if the first finishes preparing later. (Review focus 3)
- [ ] A missing row is skipped with a message, and a run of 10 failures in a row stops playback. (Review focus 5)
- [ ] An undecodable file is prepared once more with its codec removed from `playable`, then skipped.
- [ ] Before a track is loaded by hand, a 401 sets `loginNeeded`, and the current track keeps playing.
- [ ] Media Session has metadata, cover, position, and the five actions. The browser tab title is the song.
- [ ] After a reload, the playlist and position return, paused.
- [ ] When `profileId` changes, playback stops, the old profile's state is saved, and the new profile's is restored, paused. A listen in progress is credited to the old profile.
- [ ] `deviceSettings.quality` is sent with every prepare, and `lastPlayedAt` is updated while playing.
- [ ] The bar matches the mockup: previous, play, next, moodbar, shuffle, repeat, and profile, with a volume control only where setting volume works. On the phone, shuffle and repeat are in the playlist footer.

### Task 29: Playlist pane

Tier: standard. Builds on: 28.

**Creates:** `web/src/playlist/{PlaylistPane,Row,Header,columns,SaveControls}.tsx`, and tests.

- [ ] Columns: number, title, artist, album, mood, rating, length, year, genre, score, play count, and last played. The first seven show by default, and the choice is kept per device. Under 700 px of pane width, rows have two lines.
- [ ] Tap plays on touch, and double-click or Enter with a mouse or keyboard. The three-dot menu has Queue, Stop after this track, Rate, Select, Move, and Remove.
- [ ] Marks: a number for queued rows, a square for stop-after, purple for the current row, and dimmed text for missing tracks.
- [ ] Select mode allows removing, queuing, and dragging several rows by a handle. Dragging near the edge scrolls. Move up and Move down do the same without dragging.
- [ ] Tapping a column header sorts, and again reverses. Undo appears after sorting, clearing, removing, or replacing.
- [ ] The header shows the name with "(changed)", Save, Save as, Clear, and a text filter that hides rows without affecting playback. A 409 on Save offers Replace or Save as.
- [ ] The footer shows the number of tracks and total time. 5,000 rows scroll smoothly.

### Task 30: Collection pane

Tier: standard. Builds on: 22.

**Creates:** `web/src/collection/{CollectionPane,Tree,FilterBar,GroupMenu}.tsx`, one line in the sidebar registry, and tests.

- [ ] Four presets and a custom choice of up to three levels, kept per device.
- [ ] Levels load when opened. The filter waits 250 ms, ignores late answers, and opens the tree when there are 20 or fewer albums.
- [ ] Every node and track has a plus button that appends, and a menu with Append, Queue, Play now, and Replace playlist. Double-click appends. Dragging onto the playlist appends.
- [ ] Dividers are headings, not buttons. An empty collection says whether a scan is running or the library is unavailable. No results offers to clear the filter.

### Task 31: Profiles and settings screens

Tier: standard. Builds on: 22.

**Creates:** `web/src/profiles/{ProfileGate,ProfileSwitch}.tsx`, `web/src/settings/SettingsScreen.tsx`, and tests. **Edits:** `web/src/App.tsx`.

- [ ] First use: choose a profile, with the suggested one first, or create one. Then ask "Just me" or "Shared".
- [ ] A shared device asks who is listening when opened after 30 minutes without playback, and never while music plays. Test with a fake clock.
- [ ] Switching sets `profileId`, and nothing else. Task 28 reacts to it.
- [ ] Settings: streaming quality, shared device, moodbar style with a preview, profile name and color, and the library with its last scan, errors, and "Scan now".

### Task 32: Context tab, Music

Tier: standard. Builds on: 22.

**Creates:** `web/src/context/music/{MusicTab,NowPlaying,Favorites,Albums,Home}.tsx`, one line in the context registry, and tests.

- [ ] Matches the mockup and spec 8.3, with an editable rating. Empty boxes are hidden, and a track never played says "Not played yet".
- [ ] Albums expand to their tracks. Tracks and albums have the same plus button and menu as the collection.
- [ ] Changing track quickly shows only the last one. Home appears when nothing is playing.
- [ ] The Context tab stays open, and in place, when the song changes.

### Task 33: Context tabs, Lyrics and Wiki

Tier: standard. Builds on: 22.

**Creates:** `web/src/context/lyrics/LyricsTab.tsx`, `web/src/context/wiki/WikiTab.tsx`, two lines in the context registry, and tests.

- [ ] The current line is found by position, marked, and kept in the upper third. Scrolling by hand pauses following for 5 seconds. Tapping a line seeks. Reduced motion jumps instead of scrolling.
- [ ] Plain, instrumental, none found, and "try later" each have their own state, and the source is named.
- [ ] Wiki has Artist, Album, and Title, loaded when opened, with the thumbnail, a link that opens a new tab, and the CC BY-SA line. The chosen sub-tab is kept between songs.

### Task 34: Playlists tab and smart playlist editor

Tier: standard. Builds on: 22.

**Creates:** `web/src/playlists/{PlaylistsPane,SmartEditor}.tsx`, one line in the sidebar registry, and tests.

- [ ] Smart and saved playlists in two groups. Tap opens, replacing the working playlist with an Undo message. The menu has Append, Queue, Rename, Delete with confirmation, and Edit rules for smart ones.
- [ ] The editor offers only operators that fit the field, previews the count and first 10 tracks, and explains a rule the server refuses beside that rule.
- [ ] On the phone, it opens from the Collection pane's header.

## Release

### Task 35: Container release and operator docs

Tier: standard. Builds on: 1. Needs the owner: at the end, mount the library read-only, set up the tunnel hostname, the Access policy, a long session, and the 401 option, then record memory, scan time, and transcode time.

**Creates:** `.github/workflows/release.yml`, `deploy/{compose.yaml,fig.env.example}`, `docs/{install,remote-access,backup}.md`.

- [ ] A `v*` tag builds and pushes the image to the GitHub registry. Nothing is pushed from other builds.
- [ ] Compose: `/music` read-only, a `/data` volume, 512 MB, read-only root with a temporary `/tmp`, no added privileges, and a health check. CI validates it and starts it.
- [ ] `install.md` covers a read-only NFS or bind mount into an Alpine host, file ownership in an unprivileged container, and updating.
- [ ] `remote-access.md` covers the tunnel, Access, the Cloudflare media terms with links, Tailscale as the fallback, and why the app must never be port-forwarded.
- [ ] `backup.md` covers the online backup command, restoring, and which folders can be rebuilt.

### Task 36: Browser smoke test

Tier: standard. Builds on: 5, 8, 10, 11, 12, 14, 16, 28, 29, 30, 31.

**Creates:** `web/e2e/{playwright.config,smoke.spec}.ts`, `web/e2e/serve.sh`. **Edits:** `.github/workflows/ci.yml` (one job).

- [ ] In Chromium and WebKit, at iPad and phone sizes, against the real server and generated fixtures: create a profile, wait for the scan, open an album, append it, play, see the position move, go to the next track, and see the play count rise after the short track ends.
- [ ] A second profile shows no plays. Reloading brings the playlist back.
- [ ] No console errors, and no request to another origin.

### Task 37: Gapless playback

Tier: standard. Builds on: 28. Runs after: the results of Task 23, case 4. Needs the owner: at the end, listen to a gapless album on the iPad, the phone, and a desktop.

**Creates:** `web/src/player/gapless.ts`, and tests. **Edits:** `web/src/player/engine.ts`.

- [ ] If two elements work while locked: the next track is loaded in the second element and started at the end of the first, behind the same `Engine` interface. If they fail on iOS: only on browsers where case 4 passed, with one element elsewhere.
- [ ] A seek, pause, or changed next track close to the switch never plays two tracks at once. Test each within 200 ms of the end.
- [ ] `docs/playback-lab.md` records the measured gap for each device.

## Lanes

Task 1 must merge before anything else starts. After that, "Builds on" lets a task start from another's branch.

- **Start together once Task 1 merges:** 2, 3, 15, 22, 23, 24, 25, 26, and 35.
- **After Task 2:** 7, then 8. 9, then 10. 4, 11, 12, and 17 on their own.
- **After Task 4:** 6, and 5 (also needs 3).
- **After Tasks 2 and 3:** 14, and 16 (also needs 15).
- **After Task 17:** 18 (also needs 4), then 19. 20 and 21 (both also need 6).
- **After Tasks 11 and 12:** 13.
- **After Task 22:** 27, 30, 31, 32, 33, and 34.
- **Joining up:** 28 needs 22, 24, 25, 26, and 27. Then 29, 36, and 37.

Files edited by more than one task, besides the registries: `src/fig/app.py` (3, 9), `web/src/App.tsx` (28, 31), and `.github/workflows/ci.yml` (36 only, after the scaffold). Merge each pair in number order.
