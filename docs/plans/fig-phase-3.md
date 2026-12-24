# fig phase 3 Implementation Plan: similar songs

> **For agentic workers:** This plan runs through the issue-queue skill: one task, one issue, one PR. Inside a task, use superpowers:test-driven-development. Steps use checkbox (`- [ ]`) syntax.

**Goal:** From a playlist, add similar songs from the library once, or keep playing them without an end.

**Architecture:** The browser sends the starting songs, and the server answers with picks and reasons. Points are worked out in memory with numpy from tags, moodbars, playlists, and plays. Similar artists come from ListenBrainz through the provider cache, looked up by the job worker and never by the request. The endless list of phase 2 is reused with another source.

**Tech stack:** As in v1. No new dependency.

**Spec:** `docs/spec-phase-3.md`, on top of `docs/spec.md` and `docs/spec-phase-2.md`.

Task numbers go on from phase 2's.

## Global constraints

Those of `docs/plans/fig-v1.md` and `docs/plans/fig-phase-2.md` hold. In addition:

- A request to a provider holds an artist's name, an album's title, or a MusicBrainz ID. Never a profile, a playlist, a play, or a rating.
- Picks for one profile read only that profile's `stats`, `plays`, and `playlists`.
- `POST /api/similar/next` makes no network request and never waits for one.
- Numbers measured on a real library stay out of the repository. Weights may come from them.

## Shared contracts

**Picks** (Tasks 54 and 57)

```text
POST /api/similar/next   { count: 1..50, seeds: number[1..500], upcoming: number[], recent: number[], skipped: number[] }
  -> { trackIds: number[], reasons: { [trackId]: Reason[] }, artists: 'on' | 'looking' | 'off' | 'disabled' }
```

`upcoming` and `recent` are as in phase 2, at most 1,000 each, and `skipped` is at most 1,000. When fewer than `count` songs fit, the answer is shorter. `recent` songs come back only when nothing else fits, oldest first. `artists` is the state of the similar artists: `looking` while a starting artist's lookup waits, and `disabled` when providers are off.

```ts
type Reason =                                  // at most two for a song, the strongest first
  | { kind: 'similarArtist' | 'sameArtist' | 'genre'; name: string }   // the starting artist, or the genre
  | { kind: 'years' | 'playlist' | 'sitting' }
```

**Browser state** (Tasks 56 and 57)

```ts
interface Row { /* as now */ why?: Reason[] }
interface Similar { seeds: number[]; skipped: number[] }        // both without repeats
interface Dynamic { /* as now */ playlistId: number | null      // null when similar is set
  similar: Similar | null }
type Action = /* as now */
  | { type: 'startSimilar'; name: string; picks: Pick[] }
  | { type: 'addSimilar'; picks: Pick[] }                       // once, to the end, one undo step
interface Pick { trackId: number; why?: Reason[] }              // topUp and refill take Pick[] too
const MOST_SEEDS = 500, ADD_SIMILAR = 15
```

**Similar artists** (Task 55)

```text
GET | PUT /api/similar/settings   { similarArtists: boolean }  -> { similarArtists: boolean, disabled: boolean }
```

```python
# fig/providers/base.py
class SimilarPayload: VERSION = 1; artists: list[tuple[str, float]]   # name, and 0..1, the best first
# fig/similar/artists.py
def related(conn, artists: Iterable[str]) -> dict[str, dict[str, float]]   # folded names, from the cache only
```

**Points** (Task 54). `score.py` is pure: arrays in, picks out. Starting weights, which Task 59 replaces by measured ones:

| Signal | Points of a song against one starting song |
|---|---|
| Similar artist | 4 x its number, 0 to 1 |
| Same artist | 3 |
| Shared genre | 2 x rarity: `log(N / songs with it) / log(N)`, the rarest shared genre |
| Years | `exp(-difference / 10)`, and 0.4 when either is unknown |
| In a saved playlist together | 2 |
| Played within 30 minutes of each other, at least twice | 2 |
| Moodbar | 0.5 x `exp(-distance / 4)` over the 16 features, and 0.25 when unknown |

A song's points are the mean of its three best matches (fewer when there are fewer starting songs), plus taste: `(rating - 5) / 5`, or `(score - 50) / 100` without a rating, or 0. A song played in the last day loses 2. One not played for a year, with a rating of 7 or more, gains 0.5. A song by an artist in `skipped` loses 1.5 for each skipped song, at most 3. Songs under 1.5 points do not fit.

**Migrations:** 0013 moodbar features (53), 0014 house settings (55). They may merge in any order.

## Review focus

Conditions the spec implies that are most likely to bite someone. Each has a test in the task named.

1. The list has the same song twice, or a starting song's file is missing. It still works, and counts the song once. (Task 54)
2. Two artists share a name. The wrong one's similar artists are never used. (Task 55)
3. The answer arrives after the listener pressed Go back or started another list. It is dropped. (Task 57)
4. A page still holds an endless list saved by phase 2. It loads and goes on. (Task 56)
5. The server cannot reach ListenBrainz for a week. Picks still come, and no job repeats without a pause. (Task 55)

---

## Server

### Task 53: What a moodbar says

Tier: standard. Builds on: none.

**Creates:** `src/fig/moodbar/features.py`, `src/fig/migrations/0013_moodbar_features.sql` (`ALTER TABLE moodbars ADD COLUMN features BLOB`). **Edits:** `src/fig/moodbar/{store,job}.py`. **Tests:** `tests/moodbar/`.

**Produces:** `features(data: bytes) -> bytes`, 16 little-endian float32: mean and spread of red, green, and blue, mean and spread of each color's share of the brightness, the 10th, 50th, and 90th percentile of brightness, and the mean step between neighbors.

- [ ] A black moodbar and one with a single color give finite numbers. Two equal moodbars give equal bytes. Data that is empty or not a multiple of 3 gives `b""`.
- [ ] Building a moodbar stores its features in the same write. The backfill job fills them for moodbars that have none, 500 at a time, without decoding any music.
- [ ] A changed file clears the features together with the moodbar.

### Task 54: Picking similar songs

Tier: heavy. Builds on: 53.

**Creates:** `src/fig/similar/{__init__,load,score}.py`, `src/fig/api/similar.py`. **Edits:** `src/fig/api/registry.py`. **Tests:** `tests/similar/`.

**Produces:** the route, and `pick(library: Library, listener: Listener, wanted: Wanted, *, related, now: int, seed: int | None) -> list[Picked]`. Until Task 55, `related` is empty and `artists` is `off`.

- [ ] Each signal alone puts the song that has it above one that does not. Without any year, genre, or moodbar, nothing fails and the order is by the rest.
- [ ] Starting songs of two kinds get picks of both, and not only of the larger one.
- [ ] Never picked: a song in `seeds` or `upcoming`, one rated 2 half stars or less, a missing one, and one with the same folded artist and title as any of these.
- [ ] At most 2 songs by one artist in every 15, and never two in a row. With starting songs by one or two artists, neither limit holds for those artists.
- [ ] With a fixed `seed` the picks are equal. Without one, two calls differ. Picks are drawn from the best `5 x count`, with a chance that falls evenly from the first to the last.
- [ ] Over 200 top-ups on a library of two kinds of 1,000 made-up songs, at least 95 of 100 picks are of the starting kind.
- [ ] A second profile's plays, ratings, and playlists do not change the picks of the first, compared with a fixed `seed`.
- [ ] Repeated ids count once. Ids that are unknown are ignored, and a missing starting song still counts as one. No known starting song at all is 400 `no_seeds`.
- [ ] 15 picks from 15,000 songs with 100 starting songs take under 300 ms (`tests/timing.py`). The tag arrays are kept between calls and read again after a scan changed the library.

### Task 55: Similar artists

Tier: heavy. Builds on: 54.

**Creates:** `src/fig/providers/listenbrainz_artists.py`, `src/fig/similar/{artists,job}.py`, `src/fig/migrations/0014_house_settings.sql` (`house_settings(key TEXT PRIMARY KEY, value TEXT NOT NULL CHECK (json_valid(value)))`). **Edits:** `src/fig/providers/{base,cache,registry,http}.py`, `src/fig/jobs/registry.py`, `src/fig/api/similar.py`. **Tests:** `tests/providers/`, `tests/similar/`, with recorded answers.

**Produces:** provider kind `similar`, job kind `similar_artists` with the artist's track id as its key, the settings route, and `related`.

The address is `https://labs.api.listenbrainz.org/similar-artists/json` with `artist_mbids` and `algorithm=session_based_days_7500_session_300_contribution_5_threshold_10_limit_100_filter_True_skip_30`. It is ListenBrainz's experimental service. The documented one, `/1/lb-radio/artist/`, was tried: it gives a random part of the similar artists, without an order. Each number is the artist's `score` divided by the highest one in the answer.

- [ ] The ID comes from the tag. Without one, it comes from the release group that matches artist and album exactly, as the cover search does it. Without that, it comes from the artist search, only when exactly one artist has this name. Otherwise it is not found.
- [ ] Two artists of one name: with the album, the right one is taken. Without it, neither.
- [ ] Found answers expire after 90 days, and not found after 7. Lyrics, wiki, and cover answers keep their times.
- [ ] `labs.api.listenbrainz.org` gets one request per second, across both processes.
- [ ] A refusal, a slow answer, a page instead of JSON, and a list with a wrong shape are each "try later". A job that fails waits as the other lookups do, and is not queued again by the next top-up before that.
- [ ] While the switch is off, or providers are, no job is queued and a waiting one asks nothing. What is cached is not used while the switch is off.
- [ ] A top-up queues only its starting artists that have no answer yet, 50 at most, and answers at once with `looking`.
- [ ] No log line holds an artist's name.

## Browser

### Task 56: The similar list's state

Tier: heavy. Builds on: none. Pure functions, no server.

**Edits:** `web/src/playlist/{dynamic,working}.ts`, `web/src/player/saved.ts`.

**Produces:** the types and actions in the contract.

- [ ] `startSimilar` keeps the rows and the song that plays, puts what they were into `before`, and takes the rows' tracks as `seeds`. Upcoming rows stay and play first. With more than 500 rows, seeds are 500 taken evenly.
- [ ] Rows added by hand join `seeds`. Rows that a top-up adds never do. Undoing the addition takes them out.
- [ ] `addSimilar` adds to the end, selects the rows, and is one undo step. It leaves `dynamic` alone.
- [ ] `why` moves with its row, is saved with it, and is dropped when it is damaged.
- [ ] A list saved by phase 2, without `similar`, loads as before and goes on. One with neither a `playlistId` nor `similar` loses `dynamic` and keeps its rows.
- [ ] Everything Task 39 lists holds for a similar list too: its tests run for both.

### Task 57: Adding and playing similar songs

Tier: heavy. Builds on: 54 and 56.

**Edits:** `web/src/player/{endless,createPlayer,commands}.ts`, `web/src/playlist/{PlaylistPane,DynamicBar}.tsx`. **Creates:** `web/src/playlist/why.ts`.

- [ ] The playlist's menu has **Add similar songs** and **Keep playing similar songs**. Both are disabled in an empty list. The second one is not offered while the list is endless already.
- [ ] The header says `Similar to <name>, endless`, or `Similar songs, endless` for a list without a name.
- [ ] Skipping a song that fig picked puts it into `skipped`. A song passed over because it cannot be played does not count.
- [ ] A picked song's menu has **Why this song?**, which opens a sheet with one sentence for each reason. Names in it are shown as text.
- [ ] With no picks, a message says that no other song fits. With `artists` at `off`, a line under the list says where to turn the switch on, and it can be closed for good on that device.
- [ ] An answer that comes after Go back, Stop adding, or another start is dropped. A failed request is tried again as in phase 2.

### Task 58: The switch

Tier: standard. Builds on: 55.

**Edits:** `web/src/settings/LibrarySection.tsx`, `docs/remote-access.md` or the page that lists what fig sends, `README.md`.

- [ ] **Use similar artists from ListenBrainz** is off at first. Its text says that names or IDs of artists are sent, and nothing about who listens. It says that it holds for the whole house.
- [ ] With providers off, it is disabled and says why. A failed save puts it back and says so.

## Joining up

### Task 59: Weights by measurement

Tier: standard. Builds on: 55. Needs the owner: runs on the owner's library, with the switch on.

**Creates:** `scripts/measure_similar.py`. **Edits:** the weights in `src/fig/similar/score.py`.

- [ ] It reads a copy of the database, writes nothing, and finishes in about a minute. For 1,000 songs it hides the song's album and prints how often the best ten are by the same artist, for each signal and for all, against chance. With saved playlists, it hides a fifth of each and prints how many come back.
- [ ] Each weight that is changed gets its reason in the PR, in words and without the library's numbers.

### Task 60: Smoke test for phase 3

Tier: standard. Builds on: 57 and 58.

**Edits:** `web/e2e/smoke.spec.ts`, `scripts/make_fixtures.py`.

- [ ] In Chromium and WebKit, at both sizes: add similar songs, undo, read a reason, keep playing through three song changes, then Go back.
- [ ] The sheet and the switch meet 4.5 to 1 in both themes. The job stays under 5 minutes. Nothing leaves the machine: providers are off.

## Lanes

- **Start together:** 53 and 56.
- **After that:** 54 (53), then 55 and 57 side by side (54, and 56 for 57), then 58 (55).
- **Last:** 59 (55) and 60 (57 and 58).

Files edited by more than one task, besides the registries: `src/fig/api/similar.py` (54, 55) and `src/fig/similar/score.py` (54, 59).
