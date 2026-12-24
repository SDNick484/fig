# Reference survey: Clementine and Strawberry

What the two reference players do for each planned fig feature, where the code
is, and what to port, adapt, or rethink for a browser client with a Python
server.

Surveyed 2026-12-23, read-only:

| Repo | Commit | Notes |
|---|---|---|
| Clementine | `de961d081` | Still has score, song info, podcasts |
| Strawberry | `2bc1a0c94` | Cleaner schema, filter parser, scanner; dropped score and song info |

Paths are relative to each repo, prefixed `C:` (Clementine) or `S:`
(Strawberry). Verdicts: **port** (keep the algorithm), **adapt** (keep the
model, new implementation), **rethink** (do not follow the reference).

## Findings that change the plan

1. **Neither repo contains the 1.4 Context Browser.** Strawberry's
   `S:src/context/` is a cover, technical data, and lyrics. Clementine's
   `C:src/songinfo/` is a biography, last.fm track info, and lyrics. Neither
   has "other albums by this artist" or "favorite tracks by this artist". The
   layout has to come from Amarok 1.4 itself, and the queries are ours.
2. **The score formula exists only in Clementine**
   (`C:src/library/librarybackend.cpp`, `kNewScoreSql`).
3. **The reference incremental scan misses in-place tag edits.** Both watchers
   skip a whole directory when the directory mtime is unchanged, but rewriting
   a file in place changes only the file mtime. On a desktop, inotify covers
   the gap. A library edited on another host sends no reliable inotify events,
   so fig must compare every file.
4. **The moodbar is not a plain three-band split.** It uses 128 linear bins, 24
   Bark bands folded into thirds, and a two-pass outlier trim. The trim is what
   makes the colors look right.
5. **Nothing can be saved beside the music.** Both players can write `.mood`,
   `.lrc`, covers, and ratings into the library. fig only reads those files.
6. **Statistics are tied to a file row.** With a read-only library the database
   is the only copy, so a renamed file must not lose its history. Strawberry
   solves this with an optional Chromaprint fingerprint.

## Collection scanner and schema

Files: `S:src/collection/collectionwatcher.cpp`,
`S:src/collection/collectionbackend.cpp`, `S:data/schema/schema.sql`
(version 33), `S:src/tagger/taggertaglib.cpp`; `C:src/library/`,
`C:data/schema/`.

Data model: `directories`, `subdirectories` (path and mtime), and one wide
`songs` table. Album and artist are text columns, not tables.

| Aspect | Reference | Verdict |
|---|---|---|
| Wide `songs` table | One row per track, text columns, no joins | Adapt. It fits group-by on any column |
| Sort tags (`artistsort`, and so on) | Stored, optional in sorting | Port |
| `effective_albumartist`, `effective_originalyear` | Stored fallbacks | Port |
| Compilation state | `compilation` (tag), `_detected`, `_on`, `_off`, and a stored `_effective` | Port |
| Detection rule | More than one effective album artist for the same album in the same directory | Port |
| Missing files | Marked `unavailable`, expired after N days, so an unmounted disk does not erase stats | Port. Essential for a network library |
| Change detection | Directory mtime, then file mtime | Rethink (finding 3): stat every file, compare mtime and size |
| Moves | Chromaprint match, optional | Rethink: a cheaper identity is open for the spec |
| MusicBrainz IDs | Ten columns, including artist, album, recording, and release group | Port the ones the wiki and scrobbler need |
| Statistics in `songs` | Same row as tags | Rethink: a separate table, so a rescan cannot touch them |
| CUE sheets | Large share of the watcher's complexity | Decide in the spec |
| Folder art | Filter names in order, then the largest image (`PickBestArt`) | Port |

## Collection browser

Files: `S:src/collection/collectionmodel.{h,cpp}`,
`S:src/collection/savedgroupingmanager.cpp`; `C:src/library/librarymodel.h`.

- `Grouping` is up to three levels, each from a `GroupBy` enum (21 values in
  Strawberry, 14 in Clementine), and can be saved under a name. **Port.**
- Top-level nodes get letter dividers. Sorting can skip leading articles.
  Compilations collect under Various Artists. **Port.**
- The model builds the whole tree in memory. **Rethink:** ask the server for
  one level at a time.

## Filter bar

Files: `S:src/filterparser/filterparser.cpp` and its comparators.

Grammar: bare terms are ANDed; `OR`, parentheses, `-` for negation, quotes,
`column:value`, and numeric operators (`year:>=1990`, `rating:>3`,
`length:<4:00`). An unknown column prefix is treated as text, so `re:zero`
works. Incomplete input while typing (`foo OR`) is tolerated.

**Port** the grammar and its edge cases. **Rethink** evaluation: compile to
parameterized SQL instead of filtering rows in memory.

## Playlist and queue

Files: `S:src/playlist/playlist.cpp`, `S:src/playlist/playlistsequence.h`,
`S:src/queue/queue.cpp`.

- Play order is a separate list of row indexes (`virtual_items_`), so shuffle
  never moves visible rows. **Port.**
- Next-track priority: queue, then virtual order, then the repeat mode.
  **Port.**
- Repeat: Off, Track, Album, Playlist, OneByOne, Scan (intro). Shuffle: Off,
  All, InsideAlbum, Albums, Grouping. **Port** the useful subset.
- Shuffle puts the current track first, and new items are merged at random
  positions after it. "Previous" follows real history. **Port.**
- Stop-after marks a single row, not a global flag. **Port.**
- The queue holds references to playlist rows, not copies. **Port.**
- Undo is a command stack for insert, remove, move, sort, and shuffle.
  **Adapt.**
- `playlist_items` copies every song column so it can hold items that are not
  in the collection. **Rethink:** store a track reference and a position.

## Playback

Files: `S:src/engine/gstengine.cpp`, `S:src/core/player.cpp`.

GStreamer preloads the next track on "about to finish". Automatic crossfade is
skipped between tracks of the same album. **Rethink** the engine, since the
browser owns decoding. **Port** the same-album rule.

## Statistics and score

Files: `C:src/library/librarybackend.cpp`, `C:src/playlist/playlist.cpp`,
`C:src/ui/mainwindow.cpp`, `C:src/core/player.cpp`.

With `p` as the fraction played (1.0 for a counted play) and all values read
before the update:

```text
playcount <= 0:  score = (p * 100 + score) / 2
otherwise:       score = (score * (playcount + skipcount) + p * 100)
                         / (playcount + skipcount + 1)
```

Score is an integer from 0 to 100 and starts at 0, so a first full play gives
50. Integer storage loses precision at each step; fig should store a real.

When a play counts:

- At half the track length, limited to between 31 seconds and 4 minutes (the
  upper limit has a 1 minute option). Shorter tracks count when they finish.
- A seek restarts the measurement from the seek position, and also clears the
  "already counted" flag, so seeking after a counted play can count it twice.
  Do not port that.

When a skip counts: the user moves on after more than 5 seconds, with more than
5 seconds left, before 95 percent played (98 percent for tracks over 20
minutes).

Rating is separate from score: a real from 0 to 1 with -1 for unrated, shown as
half stars. **Port** the formula and thresholds. "First played" is not stored
by either player, so a play history table is needed.

## Moodbar

Files: `S:src/moodbar/moodbarbuilder.cpp`, `S:src/moodbar/moodbarpipeline.cpp`,
`S:src/moodbar/moodbarrenderer.cpp`, `S:src/engine/gstfastspectrum.cpp`; the
Clementine copies are equivalent.

Builder, all of it **port**:

1. Decode to mono at the file's native sample rate. The bin to band mapping
   depends on the rate, so resampling changes the colors.
2. FFT size 254 (`2 * 128 - 2`), no window, no overlap, giving 128 bins. Power
   is `|X|^2 / nfft^2`, averaged over each 100 ms interval. A final partial
   interval is dropped.
3. Assign each bin to one of 24 Bark bands using the frequency table and the
   integer arithmetic in `BandFrequency`.
4. Sum power per band, square each sum, add bands 0-7, 8-15, and 16-23 into
   red, green, and blue, and take square roots.
5. Normalize each channel: drop the exact minimum and maximum, find the mean,
   then the means above and below it, then the means beyond those. The limits
   are `max(avg + 2 * (avgb - avg), avgbb)` and
   `min(avg + 2 * (avgu - avg), avguu)`. Clamp to 0 to 1.
6. Average the frames into 1000 columns, scale by 255, and truncate to bytes:
   3000 bytes in RGB order, no header.

Use Strawberry's handling of silent tracks (fall back to the mean when a bucket
is empty). A track shorter than one interval has no moodbar.

Renderer, **port** to canvas: build a hue histogram, remap hues above a
threshold evenly across the style's range, then scale saturation and value.
With `n` samples (integer division):

| Style | Threshold | Hue start | Hue range | Sat % | Value % |
|---|---|---|---|---|---|
| Normal | `n / 360 * 3` | 0 | 359 | 100 | 100 |
| Angry | `n / 360 * 9` | 45 | -45 | 200 | 100 |
| Frozen | `n / 360 * 1` | 140 | 160 | 50 | 100 |
| Happy | `n / 360 * 2` | 0 | 359 | 150 | 250 |
| System | `n / 360 * 3` | highlight hue - 20 | 20 | highlight saturation | highlight value / 2 |

The bar is mirrored vertically, with full color in the middle row. The renderer
must accept any length divisible by 3: the bundled `sample.mood` is 501 bytes.

Existing files are looked up as `.<basename>.mood`, then `<basename>.mood`,
beside the track. fig can read both and write only to its data volume.

## Lyrics

Files: `S:src/lyrics/lrcliblyricsprovider.cpp`, `S:src/utilities/lrcutils.cpp`,
`S:src/context/contextview.cpp`; `C:src/songinfo/lyricsfetcher.cpp`,
`C:src/songinfo/lrcparser.cpp`.

- Clementine already uses the order fig wants: tag, sidecar (`.lrc`, then
  `.txt`), then LRCLIB. **Port.**
- LRCLIB: exact `/api/get` with artist, title, album, and duration, then
  `/api/search` accepting only the same normalized artist and title within 10
  seconds. **Port** Clementine's version; Strawberry has no search fallback.
- LRCLIB asks for an identifying User-Agent and sends 429 with `Retry-After`.
  Clementine honors it globally. **Port.** An instrumental flag is a valid
  cached answer, not a miss.
- Tags: ID3 `USLT` and `SYLT`; Vorbis and APE `LYRICS`, `UNSYNCEDLYRICS`, and
  `SYNCEDLYRICS`, any of which may contain LRC text.
- LRC parser: several timestamps per line, `offset`, 1 to 3 fraction digits,
  metadata tags, and a cap on expansion. **Port** Strawberry's.
- Current-line highlight and click to seek. **Port.**
- HTML scrapers and Genius: **dropped.**

## Wiki

Files: `C:src/songinfo/artistbiography.cpp`. Strawberry has none.

Clementine resolves artists through a server run by its own project, then reads
the MediaWiki Action API. fig must not use that server. **Rethink:** resolve
through MusicBrainz and Wikidata as the brief says.

Wikipedia's REST summary endpoint answered normally on the survey date with no
deprecation header, but Wikimedia is retiring RESTBase, the service historically
behind it. The Action API (`prop=extracts|pageimages`, `exintro`) returned the
same content. Keep the choice behind the provider. Wikipedia text needs a CC
BY-SA attribution line, which Clementine shows.

## Smart and dynamic playlists

Files: `S:src/smartplaylists/smartplaylistsearchterm.{h,cpp}`,
`smartplaylistsearch.cpp`, `playlistquerygenerator.cpp`; default lists in
`C:src/library/library.cpp`.

A search is And, Or, or All over terms of (field, operator, value), plus a sort
and a limit. It compiles to one parameterized `SELECT`. **Port** the model; it
suits a server well. Defaults worth keeping: never played, last played, most
played, favorite tracks (by score), and newest tracks.

A dynamic playlist keeps 5 played and 15 upcoming tracks and tops itself up.
**Port** after the static version works.

## Covers

Files: `S:src/covermanager/`, `C:src/covers/`.

Order is embedded, folder image, then fetched. Providers return candidates that
are scored on artist and album match, size, and shape. MusicBrainz with the
Cover Art Archive needs no key and one request per second; most others need
keys or accounts. **Adapt:** one keyless provider, saved to the data volume.

## Equalizer and crossfade

Files: `S:src/equalizer/equalizer.cpp`, `S:src/constants/equalizerconstants.h`.

Bands: 60, 170, 310, 600, 1000, 3000, 6000, 12000, 14000, and 16000 Hz. Sliders
run from -100 to 100, mapped to -24 to +12 dB, plus a preamp. **Port** the
constants and presets; use ten `BiquadFilterNode`s.

Routing audio through Web Audio can affect background playback on phones, so
this needs a hardware test and should be off by default.

## Analyzer

Files: `S:src/analyzer/blockanalyzer.cpp`, `S:src/analyzer/fht.cpp`.

The 1.4 block analyzer: 4x2 pixel blocks with 1 pixel gaps, 32 to 256 columns, a
logarithmic height scale, falling caps, and a 90-step fade. **Port** the
drawing; use `AnalyserNode` in place of the FHT. It has the same Web Audio cost
as the equalizer.

## Scrobbling

Files: `S:src/scrobbler/`, `C:src/internet/listenbrainz/`,
`C:src/internet/lastfm/`.

Both players use the play-count threshold above, send "now playing", and keep an
offline cache of pending scrobbles. **Adapt**, server side, with the same
retrying queue. ListenBrainz needs one user token; Last.fm needs an API key and
a session.

## Everything else

| Feature | Files | Verdict |
|---|---|---|
| On-screen display | `S:src/osd/` | Rethink: Media Session, optional notifications |
| Podcasts | `C:src/internet/podcasts/` | Large and separate from the library |
| Internet radio | `S:src/radios/` | Small, but plain HTTP streams need a server proxy |
| MCP endpoint | None | New work |

## Licensing

fig is GPL-3.0-or-later. The builder, renderer, filter parser, smart playlist,
LRC, score, equalizer, and block analyzer files are GPL-3.0-or-later. Both
copies of `gstfastspectrum.cpp` are under the GNU Library GPL, version 2 or
later, which is compatible. Each ported file keeps the original copyright lines
and names its source file and commit.
