# fig phase 2 Implementation Plan

> **For agentic workers:** This plan runs through the issue-queue skill: one task, one issue, one PR. Inside a task, use superpowers:test-driven-development. Steps use checkbox (`- [ ]`) syntax.

**Goal:** Dynamic playlists, a dark theme, a cover manager, ListenBrainz, and an MCP endpoint.

**Architecture:** Everything extends v1 where it already has a place for it. The browser keeps the endless list and asks the server for picks. Chosen covers and ListenBrainz accounts are new tables, worked on by the existing job worker. The MCP endpoint is a separate small service in `mcp/` that calls fig over HTTP.

**Tech stack:** As in v1. `mcp/` alone also has the `mcp` package, version 2.

**Spec:** `docs/spec-phase-2.md`, on top of `docs/spec.md`.

Task numbers go on from v1's. Issue numbers differ, because pull requests took the numbers between.

## Global constraints

Those of `docs/plans/fig-v1.md` hold, with its "Every task" list and its HTTP rules. In addition:

- State, events, and requests from a v1 browser keep working. A page left open during an update must not lose its playlist or its plays.
- Colors come from tokens in `web/src/theme.css`. After Task 41, no other file holds a color value, except profile colors and moodbar styles.
- A ListenBrainz token, the MCP secret, and an email are never in a response, a log line, a URL, or an error message. (The profile routes take an email, as in v1.)
- Files that `mcp/shared.lock` covers are never edited here.

## Shared contracts

**Dynamic playlists** (Tasks 38 to 40)

```text
POST /api/smart/{id}/next   { count: 1..50, upcoming: number[], recent: number[] }  -> { trackIds: number[] }
```

`upcoming` is the song playing and those after it. `recent` is what the list has added, oldest first, at most 1,000. Picks are the matches in the rules' order, without either. If fewer than `count` are left, matches in `recent` follow, oldest first, still without `upcoming`. The rules' own limit is ignored. 404 when the smart playlist is gone.

```ts
interface Dynamic { playlistId: number; name: string; recent: number[]
  before: Working | null }                    // the replaced playlist; its own `dynamic` is null
interface Working { /* v1's fields */ dynamic: Dynamic | null }
type Action = /* v1's */
  | { type: 'startDynamic'; playlistId: number; name: string; trackIds: number[] }
  | { type: 'topUp'; trackIds: number[] }     // to the end
  | { type: 'refill'; trackIds: number[] }    // in place of the upcoming rows
  | { type: 'stopDynamic' }
  | { type: 'goBack' }
const KEEP_PLAYED = 5, KEEP_UPCOMING = 15, KEEP_RECENT = 1000
function missingUpcoming(w: Working): number  // how many to ask for; 0 when not dynamic
```

**Covers** (Tasks 43 to 45). `{trackId}` is any track of the album, as in `/api/albums/{trackId}/tracks`.

```text
GET    /api/cover-albums?missing=0|1&filter=   -> { checking: boolean, albums: CoverAlbum[] }
PUT    /api/albums/{trackId}/cover             the image itself as the body    -> { hash }
DELETE /api/albums/{trackId}/cover             back to automatic               -> { hash | null }
GET    /api/albums/{trackId}/cover-candidates?q=
                                               -> { status: 'ok' | 'later' | 'off', query, candidates: Candidate[] }
GET    /api/cover-candidates/{id}              a small image, or 404
PUT    /api/albums/{trackId}/cover-candidate   { id }                          -> { hash }
GET | POST | DELETE /api/cover-lookup          read, start, stop  -> { running, done, total, found }
```

```ts
interface CoverAlbum { trackId: number; album: string; albumArtist: string; year: number | null
  trackCount: number; hash: string | null; source: 'chosen' | 'embedded' | 'folder' | 'fetched' | null }
interface Candidate { id: string; title: string; artist: string; year: number | null }  // id: a release group
```

`GET /api/covers/by-hash/{hash}?size=` serves a stored cover and never starts a lookup. The Covers screen uses only this one. Existing cover responses change to `private, max-age=300`, so a new choice is seen on other devices within five minutes. The device that made it sees it at once.

**ListenBrainz** (Tasks 46 to 48)

```text
PlayEvent gains startedAt?: number (Unix seconds)
GET    /api/listenbrainz        -> Account
PUT    /api/listenbrainz        { token }  -> Account, or 400 bad_token, or 503 unavailable
POST   /api/listenbrainz/past   -> Account
DELETE /api/listenbrainz        -> Account
```

```ts
interface Account { status: 'none' | 'on' | 'refused' | 'disabled'    // disabled: providers are off
  userName: string | null; waiting: number; pastPlays: number         // pastPlays: not sent, and not asked for
  lastSentAt: number | null; problem: string | null }
```

**Listening history and MCP** (Tasks 49 to 51)

```text
POST /api/search   { filter?: string, rules?: object, sort?: { field, descending }, limit: 1..200, offset }
                   -> { total, tracks: Track[] }          filter or rules, not both
GET  /api/history?by=play|track|artist|album&since=&until=&limit=&offset=
                   -> { total, items: [{ at | null, plays, trackId | null, title, artist, album }] }
POST /api/mcp/profile   { email }, with X-Fig-Mcp-Secret  -> { profileId, name }
```

**Migrations:** 0009 chosen covers (43), 0010 play start (46), 0011 ListenBrainz (47), 0012 cover lookup (44). They may merge in any order, except that 0012 needs 0009, and 0011 needs 0010.

**Settings:** `FIG_MCP_SECRET` (49).

## Review focus

Conditions the spec implies that are most likely to bite someone. Each has a test in the task named.

1. The answer to a top-up arrives after the listener ended the endless list or started another. It is dropped. (Task 40)
2. The connection to ListenBrainz breaks after it accepted a batch. Nothing is lost, and the plays go out again with the same start time. (Task 47)
3. A listener connects a second account. Plays from before that stay unsent until they ask. (Task 47)
4. A scan finds a better folder image for an album with a chosen cover. The choice stays. (Task 43)
5. Someone signs in to the MCP endpoint with an email that no profile has. No tool returns anyone's data. (Task 50)

---

## Dynamic playlists

### Task 38: Picks for a dynamic playlist

Tier: standard. Builds on: none.

**Edits:** `src/fig/smart/sql.py`, `src/fig/api/smart.py`. **Tests:** `tests/smart/`.

**Produces:** `next_ids(conn, rules, profile_id, *, count, upcoming, recent, now=None, seed=None) -> list[int]` and the route in the contract.

- [ ] Sorted rules continue in order: picks 1 to 15, then 16 to 30, with the first 15 in `recent`. Random rules give a new order each time.
- [ ] With 3 matches, one playing and two upcoming, the answer is empty. With one playing and one upcoming, it is the third. With all three in `recent`, the oldest comes first.
- [ ] A limit of 5 in the rules does not limit the picks. Missing tracks are never picked.
- [ ] `recent` over 1,000 or `count` over 50 is 400. Unknown ids in either list are ignored. With 15,000 tracks it answers in under 300 ms.

### Task 39: Dynamic playlist state

Tier: heavy. Builds on: none. Pure functions, no server.

**Creates:** `web/src/playlist/dynamic.ts`. **Edits:** `web/src/playlist/{working,order}.ts`, `web/src/player/saved.ts`.

**Produces:** the types and actions in the contract.

- [ ] `startDynamic` replaces the rows, turns shuffle off, turns repeat album and playlist off, forgets `loadedFrom`, and keeps the earlier state in `before`. Starting a second one keeps the first `before`.
- [ ] When a row starts, it moves to follow the played rows, and played rows over 5 leave from the top. Previous goes back without moving or trimming anything. A queued row that starts is moved the same way.
- [ ] `recent` gains what the list added, never what was added by hand, and keeps the last 1,000.
- [ ] `missingUpcoming` is 15 less the rows after the current one, and never negative. Rows added by hand count.
- [ ] `clear`, `replace`, and `stopDynamic` end it and drop `before`. `stopDynamic` keeps the rows and gives back the earlier shuffle and repeat. `goBack` restores `before` with its position, shuffle, and repeat.
- [ ] `setShuffle` does nothing while dynamic, and `setRepeat` takes only off and track.
- [ ] State saved by v1, without `dynamic`, loads as null. A damaged `dynamic` is dropped and the rows are kept.
- [ ] A run of 2,000 songs with seeded random edits by hand keeps every rule above, and every row key once in `order`.

### Task 40: Playing endlessly

Tier: heavy. Builds on: 39. Uses the contract of 38.

**Edits:** `web/src/player/{createPlayer,commands,PlayModes}.ts*`, `web/src/playlist/{PlaylistPane,SaveControls}.tsx`, `web/src/playlists/PlaylistsPane.tsx`. **Creates:** `web/src/playlist/DynamicBar.tsx`.

- [ ] A smart playlist's menu has **Play endlessly**, which starts the first song. No match: nothing is replaced, and a message says that no song matches.
- [ ] Each time a song starts, and after a removal, the list is topped up. One request at a time. An answer for a list that has ended or been replaced is dropped. (Review focus 1)
- [ ] A failed request is tried again at the next song and when the browser is online again, without a message. Playback never waits for it.
- [ ] 404 acts as Stop adding, with the message that the smart playlist is gone.
- [ ] The bar shows "<name>, endless", **Refill**, and **Stop adding**, with **Go back** in the menu. Played rows are dimmed. Save is hidden, and Save as makes a normal playlist.
- [ ] The shuffle button is disabled and says why. Repeat offers off and track.
- [ ] A top-up is not an undo step, and a song change ends the undo steps before it.
- [ ] Undo right after Clear brings the endless list back, still endless.
- [ ] The saved state with `before` holding 5,000 rows stays under the server's 1 MB limit. If it would not, `before` is left out of the server's copy only.

## Dark theme

### Task 41: Dark theme

Tier: standard. Builds on: none. Merge first of the web tasks: it touches most style files.

**Edits:** `web/src/theme.css`, every `web/src/**/*.css` that uses a token for text on a color, `web/src/player/commands.ts`, `web/src/settings/SettingsScreen.tsx`, `web/index.html`. **Creates:** `web/public/theme.js`, `web/src/contrast.test.ts`.

- [ ] The dark values are those in spec section 3. New tokens, light then dark: `on-bar` `#ffffff` in both, `fig-text` `#8a2a5b` and `#f08fbd`, `link` (blue text and meter fills) `#2f5486` and `#9cc0f0`, `on-warn` `#1b2840` in both, and `shadow`.
- [ ] `DeviceSettings.theme` is `auto`, `light`, or `dark`, and a stored value without it is `auto`. Settings, This device has the three choices. `auto` follows the device while the page is open.
- [ ] `theme.js` runs before the first paint and sets `data-theme`. It is a file, because the content security policy refuses inline scripts. `color-scheme` and the `theme-color` meta tag follow.
- [ ] Stars on the playing row can be read. Meter fills reach 3 to 1 against their track. Moodbars have a hairline edge.
- [ ] `contrast.test.ts` reads the tokens and checks every pair used for text at 4.5 to 1 in both themes. A lint test fails on a color value outside `theme.css` and the two allowed files.
- [ ] Look at every screen in both themes at 1180x820 and 390x844, with menus, dialogs, messages, and the login banner open.

## Covers

### Task 42: Limits that hold across processes

Tier: heavy. Builds on: none.

**Edits:** `src/fig/providers/{http,service}.py`, `src/fig/covers/store.py`. **Creates:** `src/fig/locks.py`.

**Produces:** `Limits` that the web server and the job worker share, one image decoded at a time in both together, and `ProviderService(..., patient: bool)` for work that lets others go first.

- [ ] Two processes that ask one host as fast as they can stay under one request per second together. Test with two real processes and a fake clock file or short interval.
- [ ] A 429 seen by one process stops the other until the time it gave.
- [ ] While a request from the web server waits, a patient one does not take the next slot.
- [ ] A process killed while it holds a lock does not block the other. Use locks that the system releases.
- [ ] Two large images uploaded and fetched at once are decoded one after the other.

### Task 43: Chosen covers

Tier: heavy. Builds on: none.

**Creates:** `src/fig/migrations/0009_chosen_covers.sql`, `src/fig/covers/{chosen,albums}.py`, `src/fig/api/cover_albums.py`. **Edits:** `src/fig/covers/local.py`, `src/fig/api/covers.py`, `docs/backup.md`, and the after-scan and job registries.

**Produces:** `choose_cover(conn, store, track_id, data: bytes) -> str`, `forget_cover(conn, store, track_id) -> str | None`, `GET /api/cover-albums`, `GET /api/covers/by-hash/{hash}`, and PUT and DELETE of an album's cover.

- [ ] A chosen cover is what `cover_for` returns, whatever the file, the folder, or a provider has, and after a rescan that finds a new folder image. (Review focus 4)
- [ ] It is recorded for each song of the album. A song added later takes it, also when the album has turned into a compilation. Two choices in one album: the latest wins for all.
- [ ] The original image is stored in `/data/chosen-covers/` by hash. Deleting `/data/covers` rebuilds from it. Forgetting a choice deletes an original that nothing else uses.
- [ ] An upload over 30 MB is refused while it is read, before it is all in memory. A broken image, one over 50 megapixels, or a text file is 400 and changes nothing.
- [ ] A low priority job after each scan looks at one song of each album that has not been looked at or has changed. It reads local files only. `checking` is true while it has work.
- [ ] `cover-albums` never adds a provider job. With 15,000 tracks it answers in under 300 ms. Songs without an album name are left out.

### Task 44: Finding covers

Tier: heavy. Builds on: 42, 43.

**Creates:** `src/fig/migrations/0012_cover_lookup.sql`, `src/fig/covers/{search,lookup_job}.py`, `src/fig/api/cover_search.py`. **Edits:** the router and job registries.

- [ ] Without `q`, the search is the album and its artist. The answer has the query, so that the screen can show and change it. At most 12 candidates, best match first, each release group once.
- [ ] Candidate images come through the server, small, at most 4 at once, and are kept for a day in memory or on disk with a limit. Check the Cover Art Archive's documented limits, and keep to them.
- [ ] Choosing a candidate fetches its large image and then does what an upload does. A candidate without an image is 404 and changes nothing.
- [ ] The id is checked to be a MusicBrainz id before it is put in a URL.
- [ ] The lookup of all albums runs in parts of a few minutes, so that it is never stopped by the 15 minute limit and other jobs get their turn. It goes on after a restart, stops within one album, and counts what it found. It skips albums that found nothing in the last 30 days.
- [ ] Providers off: the search says `off`, and the lookup is refused with 409.

### Task 45: Covers screen

Tier: standard. Builds on: 41. Uses the contracts of 43 and 44.

**Creates:** `web/src/covers/{CoversScreen,AlbumCover,coverVersion}.ts*`, `web/src/slots/CoversScreen.tsx`. **Edits:** `web/src/App.tsx`, `web/src/settings/LibrarySection.tsx`, `web/src/context/music/{Albums,NowPlaying}.tsx`, `web/src/collection/Tree.tsx`, `web/src/player/mediaSession.ts`.

- [ ] The list shows albums without a cover, with a switch for all albums and a filter, and is virtualized. While albums are still being checked, it says so.
- [ ] An album shows its cover, where that comes from, and the candidates as they arrive. **Use this**, **Upload**, and **Back to automatic** act on the album and then show the result.
- [ ] Upload accepts JPEG, PNG, and WebP by name, so that an iPad converts a photo before sending it. A photo over the limit gets a sentence that says what to do.
- [ ] "Change cover" is in the menu of an album and of the song playing, and opens that album.
- [ ] A change shows at once everywhere on this device, including the lock screen, through a version in cover URLs.
- [ ] **Look for missing covers** says before it starts that album names are sent to MusicBrainz. It shows progress and **Stop**.

## ListenBrainz

### Task 46: When a play started

Tier: fast. Builds on: none.

**Creates:** `src/fig/migrations/0010_play_start.sql`. **Edits:** `src/fig/api/models.py`, `src/fig/stats/events.py`, `web/src/api/types.ts`, `web/src/listening/tracker.ts`.

- [ ] `plays.started_at` is null for old plays. `startedAt` is the time that the listen's sound first moved, in whole seconds. It is optional, never later than `at`, and never in the future.
- [ ] An event without it is accepted. Events that wait in the outbox during an update are not lost.

### Task 47: Sending plays to ListenBrainz

Tier: heavy. Builds on: 46.

**Creates:** `src/fig/migrations/0011_listenbrainz.sql`, `src/fig/listenbrainz/{client,accounts,job}.py`, `src/fig/api/listenbrainz.py`, `docs/listenbrainz.md`. **Edits:** `src/fig/api/stats.py`, `src/fig/app.py`, `docs/backup.md`, and the router and job registries.

The API is described at `https://listenbrainz.readthedocs.io/en/latest/users/api/core.html`. An invalid token is answered with 200 and `valid: false`.

- [ ] Connecting checks the token and stores the account name with it. A bad one is 400 and leaves an earlier account as it was.
- [ ] Sent by itself: plays that counted after connecting. Earlier plays, and those made while disconnected, go only after `past`. What was sent is recorded by account name, so a return to the same account sends nothing twice, and another account starts empty. (Review focus 3)
- [ ] A listen has title, artist, album, length, MusicBrainz ids that have the right form, the start time, and `fig` with its version as player and client. Nothing else. Without a title or an artist it is not sent, and it does not count as waiting.
- [ ] Without `started_at`, the start is `at` less the time that a play of that length needs. Times before 1033430400 are not sent.
- [ ] Plays are marked only after a 200. A broken connection, a timeout, or a 5xx is tried again after 1, 5, 30, and 120 minutes, and then daily. 429 waits for `X-RateLimit-Reset-In`. (Review focus 2)
- [ ] 401 sets `refused` and stops. 400 for a batch halves it until the play at fault is alone, and that one is marked as refused by them.
- [ ] At most one request per second, and 500 plays and 5 MB in each. One listener's trouble does not delay another's.
- [ ] The token is not in any response, log line, or exception text. Test by searching all captured output for it.
- [ ] Deleting a profile deletes its account. Providers off: nothing is sent, and the plays wait.

### Task 48: ListenBrainz settings

Tier: standard. Builds on: 41. Uses the contract of 47.

**Creates:** `web/src/settings/ListenBrainzSection.tsx`. **Edits:** `web/src/settings/SettingsScreen.tsx`.

- [ ] The box is headed ListenBrainz, belongs to the current profile, and says whose it is. The token field is not remembered by the browser, and is emptied after saving.
- [ ] After connecting, it asks about past plays with their number, and does not ask if there are none. No is the default. The question can be reached later.
- [ ] It shows the account name, the last send, how many wait, and the problem. It is current when settings open, and every 10 seconds while plays wait.
- [ ] **Disconnect** asks first, and says that plays already sent stay on ListenBrainz.

## MCP endpoint

### Task 49: Search, history, and who is asking

Tier: standard. Builds on: none.

**Creates:** `src/fig/api/{search,history,mcp}.py`, `src/fig/history.py`. **Edits:** `src/fig/config.py`, `src/fig/app.py`, and the router registry.

- [ ] `search` takes the filter bar's text, or a smart playlist's rules with their own sort. "Rated 4 or more, and not played for a year" is a test. Errors in rules are those of `/api/smart`.
- [ ] `history` counts plays and not skips, for the listener in `X-Fig-Profile` only. By play, the newest first. Otherwise the most played first, and then by name. `since` is included, and `until` is not. Songs missing from the library are included.
- [ ] `/api/mcp/profile` exists only when `FIG_MCP_SECRET` is set, which must have 32 characters or more, or fig does not start. It is compared in constant time. A wrong or missing secret is 403, and an unknown email is 404 without repeating it. It is refused through the tunnel, whatever the secret.

### Task 50: The MCP service

Tier: heavy. Builds on: none. Uses the contract of 49.

**Creates:** `mcp/` (`pyproject.toml`, `shared.lock`, `README.md`, `scripts/sync_shared.py`, `src/fig_mcp/{server,client,http}.py`, the synced modules, `tests/`). **Edits:** `Makefile` (`setup-mcp`, `check-mcp`), `scripts/check_private.py`, `.github/workflows/ci.yml` (job "MCP").

- [ ] Tools: `search_library`, `get_track`, `get_listening`, `list_playlists`, `get_playlist`, and with `FIG_MCP_WRITES=playlists` also `create_playlist`. An unknown value means none, and is logged. No other tool exists.
- [ ] The signed-in email selects the profile, for each call. A caller without an email, or with one that no profile has, gets a sentence on how to set it, and no data. No tool has an argument that names a profile. (Review focus 5)
- [ ] Two listeners at the same time never see each other's plays or playlists. Test with interleaved calls.
- [ ] It does not start without the Access settings, the secret, and fig's address. The shared module's option to run without sign-in is not offered.
- [ ] Results are capped at 100 songs with an offset for more, and say how many there are. Tags and names are returned as data, and the instructions say not to follow them. The instructions are generic.
- [ ] `create_playlist` takes 1 to 500 track ids and a name, refuses unknown ids by listing them, and is never retried by itself.
- [ ] fig is not reachable: one sentence, without an address.
- [ ] `check_private.py` skips only the address check, and only for files that `shared.lock` covers. `sync_shared.py --check` runs in CI. `make check` leaves `mcp/` to `make check-mcp`.

### Task 51: Running the MCP service

Tier: standard. Builds on: 50.

**Creates:** `mcp/Dockerfile`, `docs/mcp.md`. **Edits:** `deploy/compose.yaml`, `deploy/fig.env.example`, `.github/workflows/{ci,release}.yml`, `docs/install.md`.

- [ ] A compose service behind the profile `mcp`, so `docker compose up` alone does not start it: read-only, no capabilities, unprivileged, 128 MB, and no volume. Only this service and fig are on their network, and its port is published on loopback by default.
- [ ] CI builds the image and starts both. Without a sign-in the endpoint refuses, `/healthz` answers, and fig refuses a wrong secret.
- [ ] The release workflow publishes `fig-mcp` with the same version.
- [ ] `docs/mcp.md`: the secret (`openssl rand -hex 32`), the tunnel route, its own Access application, the profile's email, connecting Claude, turning on playlists, and how to remove it all. `vim`, Docker, and OpenRC only.

## Joining up

### Task 52: Smoke test for phase 2

Tier: standard. Builds on: 40, 43, 45, and 41.

**Edits:** `web/e2e/smoke.spec.ts`, `scripts/make_fixtures.py`.

- [ ] In Chromium and WebKit, at both sizes: an endless playlist goes through three song changes and is topped up, then Go back. An uploaded cover shows in the player and after a reload.
- [ ] In both themes, the text on each screen and in an open menu and dialog meets 4.5 to 1 as drawn.
- [ ] The job stays under 4 minutes. Nothing leaves the machine: providers are off.

## Lanes

- **Start together:** 38, 39, 41, 42, 43, 46, 49, and 50.
- **After that:** 40 (39), 47 (46), 51 (50), 44 (42 and 43), 45 and 48 (41).
- **Last:** 52.

Files edited by more than one task, besides the registries: `src/fig/app.py` (47, 49), `web/src/player/commands.ts` (40, 41), `web/src/settings/SettingsScreen.tsx` (41, 48), `docs/backup.md` (43, 47), and `.github/workflows/ci.yml` (50, 51).
