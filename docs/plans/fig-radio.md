# fig internet radio Implementation Plan

> **For agentic workers:** This plan runs through the issue-queue skill: one task, one issue, one PR. Inside a task, use superpowers:test-driven-development. Steps use checkbox (`- [ ]`) syntax.

**Goal:** Play internet radio stations in fig, also with the screen locked, and come back by itself after a loss of Wi-Fi.

**Architecture:** The server fetches a station through a transport that reaches public addresses only, keeps the last two minutes of whole frames, and serves everyone who listens from that. The browser has a radio player of its own beside the player for songs, with its own audio element. The player bar and the lock screen show whichever of the two is in use.

**Tech stack:** As in v1. No new dependency.

**Spec:** `docs/spec-radio.md`, on top of `docs/spec.md`. What devices do is in `docs/radio-lab.md`.

Task numbers go on from phase 3's.

## Global constraints

Those of `docs/plans/fig-v1.md` hold. In addition:

- No route takes an address and returns what is there, not even in the text of an error.
- Every connection to a station goes through `src/fig/radio/fetch.py`. No setting or environment variable lets it reach a private address.
- What someone listens to is not stored and not logged: no station, no song's name, no address, at any log level.
- Radio must not change how songs play. The tests of `web/src/player/` that exist stay as they are and pass.
- With `providers_enabled` off, `GET /api/radio/stations` answers `{ stations: null }`, as every page asks it at its start and a browser reports a refusal as an error. Every other route under `/api/radio` answers 403 `radio_off`.
- Tests use made-up stations: `Example Jazz`, `Sample Classical`, and `radio.example.com`.

## Shared contracts

**Stations** (Task 62, used by 63 to 66)

```text
GET    /api/radio/stations                 -> { stations: Station[] | null }     // in order, null while radio is off
POST   /api/radio/stations                 { address: string, name?: string } | { directoryId: string }  -> 201 Station
PATCH  /api/radio/stations/{id}            { name?: string, position?: number }  -> Station
DELETE /api/radio/stations/{id}            -> 204
POST   /api/radio/stations/{id}/restore    -> Station                     // Undo, at its old place
```

```ts
interface Station { id: number; name: string; kind: 'mp3' | 'aac' | 'other'; bitrate: number | null }  // kbps
```

Errors when adding: 400 `not_allowed`, `not_a_stream`, or `hls`, 409 `station_exists` or `too_many_stations` (200 are the most), and 502 `no_answer`. Each has one plain sentence that never shows what was found. `directoryId` is Task 66's, and 400 until then.

**The stream** (Task 63, used by 64)

```text
GET /api/radio/stations/{id}/stream?n=<n>[&from=<n>&at=<ms>]
GET /api/radio/stations/{id}/now?n=<n>&at=<ms>   -> { title: string | null, problem: Problem | null }
type Problem = 'no_answer' | 'not_a_stream' | 'too_many'
```

- `n` is a random whole number below 2^48 that the browser makes for each join.
- The first answer to an `n` is 200 without a length, and begins with the kept sound, 60 seconds at most, at a whole frame. `Range: bytes=0-` and `bytes=0-1` get the same answer.
- `Range: bytes=<N>-` with N over 0 always gets 206, `Content-Range: bytes <N>-<last>/*`. It goes on at that byte of the stream `n`. If that is no longer kept, or `n` is not known, it goes on with the live program at a whole frame.
- `from` and `at` say that stream `from` was heard for `at` ms. The new stream begins there if that is kept, and as a first join otherwise.
- `now` answers with the name that belongs to the moment `at` of stream `n`, or the latest without one. A browser cannot read why a stream failed, so it asks here: `problem` is why the station does not play now.

**The fetcher** (Task 61, used by 62, 63, and 66)

```python
# fig/radio/fetch.py
Reason = Literal["not_allowed", "no_answer", "not_a_stream", "hls"]
class Refused(Exception): reason: Reason                 # its text holds nothing of the address or the answer
class Opened:                                            # use with `async with`
    kind: Literal["mp3", "aac", "other"]; name: str; bitrate: int | None
    stream: str                                          # the address to store: after .pls or .m3u, before redirects
    metaint: int | None
    def chunks(self) -> AsyncIterator[bytes]             # the body as it comes, with the names still in it
class Fetcher:
    def __init__(self, resolve=..., connect=...)         # for tests only
    async def open(self, address: str) -> Opened         # raises Refused
# app.state.radio_fetcher
```

**The radio player** (Task 64, used by 65)

```ts
// web/src/radio/player.ts
interface RadioShown { station: Station; status: 'joining' | 'playing' | 'stalled' | 'paused' | 'failed'
  title: string | null; message: string | null }
interface RadioPlayer {
  readonly shown: ReadonlySignal<RadioShown | null>      // null: the player bar belongs to songs
  readonly playing: ReadonlySignal<boolean>              // someone wants sound, so the button is Pause
  readonly names: ReadonlySignal<{ title: string; at: number }[]>   // the last 20, the newest first
  play(station: Station): void
  resume(): void; pause(): void; next(): void; previous(): void
  stop(): void                                           // ends radio, and shown is null
}
// web/src/radio/stations.ts
export const stations: ReadonlySignal<Station[] | null>; export const radioOff: ReadonlySignal<boolean>
export function reloadStations(): Promise<void>
```

**Migration:** 0015 radio stations (62).

## Review focus

Conditions the spec implies that are most likely to bite someone. Each has a test in the task named.

1. A name that resolves to a public address at first and to the router later, or redirects there. fig never connects to it. (Task 61)
2. A phone drops off without a word, and its connection stays open for minutes. It does not hold a station's place for longer than two minutes. (Task 63)
3. A break longer than what is kept. The browser joins the live program, and not a stream that throws its first minutes away. (Tasks 63 and 64)
4. The sound comes back while another try waits for its turn. That try is dropped. (Task 64)
5. Someone presses Play on a song while the radio waits for a dead station. The song plays, and the radio does not come back by itself. (Task 64)

---

## Server

### Task 61: The safe fetcher

Tier: heavy. Builds on: none. It gets a security review of its own before it is merged.

**Creates:** `src/fig/radio/{__init__,fetch,playlist_file}.py`. **Edits:** `src/fig/app.py` (`app.state.radio_fetcher`), `src/fig/providers/http.py` only to share `is_public`. **Tests:** `tests/radio/`.

Its connections are asynchronous, as a station stays open for hours. It resolves in a thread.

- [ ] Only `http` and `https`, any port, no user name or password, and at most 2,000 characters. Everything else is `not_allowed`, before any lookup.
- [ ] Every address of the name must be public (`is_public`), and it connects to the address it checked. TLS verifies the name. A name with one private address among public ones is refused. So are 127.0.0.1 in its other spellings (`127.1`, `2130706433`, `0x7f000001`), `[::1]`, `[::ffff:192.0.2.1]` with a private address in its place, link-local, and NAT64 forms.
- [ ] At most 3 redirects, each checked from the start, and one from `https` to `http` is allowed. A redirect or a line of a playlist file to a private address is `not_allowed`. Redirects in a circle end.
- [ ] A `.pls` or `.m3u` answer, known by its type or its first bytes, is read up to 64 KB, and its first address that is allowed is opened. A playlist file that names another one is followed once. `#EXT-X-` anywhere in it is `hls`.
- [ ] Headers over 16 KB, no answer within 10 seconds, or no first bytes within 10 seconds are `no_answer`. After that, 20 seconds without a byte end the stream.
- [ ] The kind comes from the type and is checked against the first bytes, which hold two MP3 or ADTS frames in a row, or `OggS`. A page, a picture, or endless zeros are `not_a_stream` after at most 64 KB. Compressed answers are not asked for and are refused.
- [ ] A station that answers `ICY 200 OK` instead of HTTP is understood.
- [ ] `icy-name` and `icy-br` are read as UTF-8, else Windows-1252, at most 255 characters, without control characters.
- [ ] It sends `Icy-MetaData: 1`, fig's user agent, and nothing else: no cookies, no referrer, and no credentials after a redirect.
- [ ] No log line at any level holds an address, a name, or a header, and none is in the text of an exception that leaves the module.
- [ ] Leaving `async with` closes the connection, also when the task is cancelled in the middle of a lookup, a handshake, or a read.

### Task 62: Stations

Tier: standard. Builds on: 61.

**Creates:** `src/fig/migrations/0015_radio_stations.sql`, `src/fig/radio/stations.py`, `src/fig/api/radio.py`. **Edits:** `src/fig/api/registry.py`. **Tests:** `tests/radio/`.

**Produces:** the station routes, and `find(conn, id) -> StationRow | None` with the address, for Task 63.

- [ ] Adding tries the address first, stores nothing if it fails, and closes the connection right after. Two tries at most run at a time, and a third gets 429 `busy`.
- [ ] The name is the one given, else `icy-name`, else the host. It is trimmed and holds 1 to 255 characters.
- [ ] The same address twice is `station_exists`, also after a `.pls` file led to it. The 201st is `too_many_stations`.
- [ ] Positions stay 0, 1, 2, and so on after moves, removals, and restores. A `position` past the end means the end.
- [ ] A removed station is gone from the list and from `find`, and restoring it brings it back at its place without asking the station. Those removed more than a day ago are deleted when another one is removed. A restore after that is 404.
- [ ] No answer of any route holds an address.
- [ ] With providers off, the list is null, and every other route is 403 `radio_off`.

### Task 63: The stream

Tier: heavy. Builds on: 62.

**Creates:** `src/fig/radio/{icy,frames,hub,convert}.py`, `src/fig/api/radio_stream.py`. **Edits:** `src/fig/app.py` (the hub starts and stops with the application), `src/fig/api/registry.py`. **Tests:** `tests/radio/`.

- [ ] Names are taken out of the stream wherever a chunk ends, also in the middle of a length or a name. `StreamTitle='It's a title';` keeps its apostrophe. Encoding and length are as in Task 61.
- [ ] Only whole MP3 or ADTS frames are kept and sent. Bytes between frames are left out, and 64 KB without a frame end the station with `not_a_stream`. Times come from the frames and not from the clock.
- [ ] The contract of the stream, line by line. A resumed stream has the same bytes as one that never broke, compared over a break in the middle of a frame.
- [ ] 120 seconds are kept, and at most 6 MB. A listener further behind is dropped. One that takes nothing stops counting when it falls behind, although its connection is still open.
- [ ] One connection serves all listeners of a station. It closes 30 seconds after the last one left. When the station breaks off, it is joined again after 1, 2, 4, 8, and then every 15 seconds, listeners keep their connection, and after 60 seconds without an answer they are let go with `no_answer`.
- [ ] A fifth station is refused with 503, `now` says `too_many`, and the four go on.
- [ ] Kind `other` goes through ffmpeg, from a pipe to ADTS at 128 kbps, with `-protocol_whitelist pipe` and `-f ogg`. ffmpeg ends with the station, also when the server stops, and one that hangs is killed.
- [ ] The type is `audio/mpeg` or `audio/aac`, set by fig, with `nosniff` and `no-store`.
- [ ] 4 stations with 5 listeners each stay under 60 MB more than none, and a stop of the server takes under 5 seconds with listeners connected.

## Browser

### Task 64: The radio player

Tier: heavy. Builds on: none. The contracts are enough to build and test it.

**Creates:** `web/src/radio/{player,silence,stations}.ts`, `web/src/player/nowPlaying.ts` or a better name for the choice between the two. **Edits:** `web/src/player/{store,mediaSession,commands,createPlayer}.ts` as little as possible, `web/lab/radio.ts` (takes `quietClip` from `silence.ts`), `web/src/api/types.ts`.

- [ ] `play` pauses the songs and joins the station within the tap. Anything that starts a song, also from the lock screen or a key, calls `stop`. The playlist, its position, and its undo steps are the same before and after.
- [ ] While it is paused, the stream's address stays in the audio element, as taking it away loses the lock screen buttons. Only a failure or a stop releases it. Resume joins the live program with a new `n`, without `from`.
- [ ] `next` and `previous` go through `stations` and around the end.
- [ ] A break is an error, an end, or 10 seconds in which the position stands still. The first new try is at once, inside the event. The next come after 1, 2, 4, 8, and then every 15 seconds, and at once on `online` and when the page is shown. Each has a new `n`, and `from` and `at` of the last stream that was heard. After 10 minutes by the clock it is `failed` and says so.
- [ ] When sound is back, every waiting try is dropped and nothing joins again.
- [ ] Silence plays from the first `waiting`, error, or end until sound is back, a pause, a stop, or `failed`. It is allowed once inside the tap. It is used on Android, and wherever `twoPlayersWork` says yes (`silenceWorks` in `web/src/radio/silence.ts`).
- [ ] On an error it asks `now`, and shows a sentence for each problem. `too_many` and `not_a_stream` are not tried again.
- [ ] The song's name is asked for every 10 seconds while it plays, with `n` and the position. Names are kept once in a row, 20 at most, until another station plays.
- [ ] The lock screen shows the station and the name, no position, and play, pause, previous, and next act on the radio while it is shown, and on the songs again after `stop`.
- [ ] The sleep timer stops the radio when its time is up. `End of this song` is not offered for radio. A timer that runs goes on when the listener changes from songs to radio or back.
- [ ] After 12 hours without a touch, a key, or a lock screen button, it pauses and says so.
- [ ] Volume follows the slider. Nothing about radio is saved, sent to `/api/stats`, or put in the outbox.

### Task 65: The Radio tab and the player bar

Tier: standard. Builds on: 64.

**Creates:** `web/src/radio/{RadioPane,AddAddress,Names}.tsx`, `web/src/radio/radio.css`. **Edits:** `web/src/sidebar/registry.ts`, `web/src/paneTab.ts` (a tab may be hidden), `web/src/layout/{panes,Phone,Wide}.ts*`, `web/src/player/{PlayerBar,PlayModes,SleepTimer}.tsx`.

- [ ] The tab comes after Playlists. On the phone it opens from the Collection pane, as Playlists does. With `radioOff` it is not there.
- [ ] A tap plays. The one that plays is marked, in words too. The menu has Rename, Move up, Move down, and Remove, with Undo.
- [ ] Add address says in a sentence what is wrong, keeps what was typed, and shows that it is trying. An empty list says what to do.
- [ ] The player bar shows the station, the song's name, and **Live** in place of the seek bar and the time. The play modes that mean nothing for radio are not shown. Waiting, trying again, and failed are said in words.
- [ ] A tap on the name opens the last 20 with their times. Names are shown as text.
- [ ] Everything works by touch and by keys, targets are 40 px high, and both themes reach 4.5 to 1.

## Joining up

### Task 66: The directory

Tier: standard. Builds on: 62 and 65.

**Creates:** `src/fig/radio/directory.py`, `src/fig/api/radio_directory.py`, `web/src/radio/Search.tsx`. **Edits:** `src/fig/api/{registry,radio}.py`, `src/fig/providers/http.py` (one request per second), `web/src/radio/RadioPane.tsx`, the page that lists what leaves the house.

```text
GET /api/radio/search?q=<1..100 characters>  -> { results: Found[] }   // 30 at most
interface Found { directoryId: string; name: string; kind: Station['kind']; bitrate: number | null; country: string; stationId: number | null }
```

- [ ] It asks Radio Browser's list of servers first, keeps it for a day, and tries a second server when one does not answer. Requests go through `ProviderHttp`.
- [ ] Results that the directory marks as broken or as HLS are left out. Only the words searched for are sent. Which station is added or played is never reported to it, and adding asks for the station by its id.
- [ ] Adding a result tries the address as any other. The answer never holds it.
- [ ] A result that is in the list already says so. A search that is overtaken by another one is dropped.
- [ ] When the directory does not answer, it says so, and that adding by address still works.

### Task 67: Smoke test and docs

Tier: standard. Builds on: 63 and 66.

**Creates:** `scripts/fake_station.py`. **Edits:** `web/e2e/{serve.sh,smoke.spec.ts}`, `README.md`, `docs/install.md`, `docs/remote-access.md`.

- [ ] The smoke server gives the app a `Fetcher` that may reach the made-up station, in a script of its own that is not part of the package. No setting does this.
- [ ] In Chromium and WebKit, at both sizes: add a station, play it, see its name, break the connection and hear it go on, pause, play a song, and see the playlist as it was. Where WebKit on the runner cannot play the stream, the test says so and checks the rest.
- [ ] The docs say what radio sends and to whom, what it uses (about 58 MB an hour at 128 kbps, twice away from home), and what it cannot do. No docs promise that an iPhone comes back while locked.
- [ ] The job stays under 5 minutes.

## Lanes

- **Start together:** 61 and 64.
- **After that:** 62 (61), then 63 (62), and beside them 65 (64).
- **Last:** 66 (62 and 65), then 67 (63 and 66).

Files edited by more than one task, besides the registries: `src/fig/app.py` (61, 63), `src/fig/api/radio.py` (62, 66), and `web/src/radio/RadioPane.tsx` (65, 66).
