# fig design

Status: approved, 2026-12-23
License: GPL-3.0-or-later
Companion: [reference survey](reference-survey.md), which has the source files,
formulas, and constants this document refers to.

## 1. Intent

fig is a self-hosted web music player that brings back the Amarok 1.4 way of
listening: a tabbed sidebar, a Context Browser that knows about the current
song, and a dense playlist as the main working surface.

The owner wants it because the desktop players descended from Amarok do not run
on the devices the household listens on, mainly iPads and phones, and are
awkward to keep current on a Windows desktop. A browser runs on all of them.

Success looks like this:

- Someone picks up an iPad, taps their profile, finds an album, and it plays,
  including with the screen locked.
- Lyrics follow the song, and the moodbar is the seek bar.
- After a few months, each person's scores and favorites are their own and feel
  right.
- It works over cellular without thought.

### Goals

- iPad in landscape and phone are the primary targets. Desktop browsers get the
  iPad layout with more room.
- One shared library, with a profile per listener.
- The server never writes to the library.
- Small enough for a host with 2 CPU cores, about 3 GB of RAM shared with other
  services, and a few GB of free disk.

### Non-goals for v1

- Offline playback or saving music to a device.
- Controlling one device from another, or handing playback between devices.
- Editing tags, renaming files, or any other write to the library.
- Parental controls or hiding explicit tracks. Every profile sees the whole
  library.
- Passwords on profiles.

### Anti-goals

fig has failed, even if it works, if:

- it looks like a generic streaming service (large cards, few tracks on screen);
- playback stops when the screen locks or the network drops for a few seconds;
- one person's listening changes another's scores;
- a rescan, a renamed folder, or an unmounted share loses play history.

## 2. Scope

| Feature | When | Reason |
|---|---|---|
| Scanner, schema, incremental rescan | v1 | Everything depends on it |
| Collection browser, group-by, filter bar | v1 | Core of 1.4 |
| Playlists, queue, stop after, repeat, shuffle | v1 | Core of 1.4 |
| Playback, transcoding, Media Session | v1 | Core |
| Listener profiles | v1 | Several people share it; costly to add later |
| Statistics: counts, score, rating | v1 | Core of 1.4 |
| Context: Music, Lyrics, Wiki | v1 | Core of 1.4 |
| Moodbar | v1 | Core of 1.4 |
| Smart playlists | v1 | The model ports cleanly to SQL and suits profiles |
| Fetching missing covers | v1 | Covers fill the context pane and the lock screen |
| Gapless playback | v1, last | Depends on the device test in section 7.4 |
| Dynamic playlists | Later | Needs smart playlists first |
| Cover manager screen | Later | Needs cover fetching first |
| Equalizer, crossfade, block analyzer | Later | Web Audio may stop in the background on iOS |
| ListenBrainz and Last.fm | Later | v1 records every play, so history can be submitted |
| MCP endpoint | Later | Small once the API is stable |
| Internet radio | Later | Needs a stream proxy, and nothing depends on it |
| Importing Clementine or Strawberry statistics | Later | Only useful if there is history worth keeping |
| CUE sheets | Later | A large share of the reference scanner's complexity |
| Dark theme | Later | Colors are CSS variables from the start |
| Podcasts | Dropped | Podcast apps do this better |
| On-screen notifications | Dropped | Media Session covers "now playing" |
| HTML lyric scrapers | Dropped | Fragile, and LRCLIB covers the need |

## 3. Approaches considered

1. **The browser runs the playlist (chosen).** Each device holds its play order,
   queue, and next track, and reports events to the server. Playback survives
   short dropouts and the next track is loaded early. One device cannot control
   another, and saving over a playlist changed elsewhere needs a rule (section
   6.2).
2. **The server runs the playlist.** Devices are remotes for a server session.
   This allows handoff, but every track change depends on the connection. It can
   be added later on top of option 1.
3. **Build on Navidrome.** Cheapest route to something playable, but two services
   on a small host, and its API would limit group-by, the filter bar, play
   history, and profiles.

The owner chose option 1.

## 4. Look and layout

The owner chose a single sidebar over three permanent panes, after trying both
in a clickable mockup. The mockup's playlist tabs were dropped later in favor of
one working playlist (section 8.2). The visual style below is the designer's
proposal.

### 4.1 iPad landscape and desktop

```text
+--+----------------------+------------------------------------------------+
|C | Music  Lyrics  Wiki  | Sunday morning (changed)  [Filter]  Save  Clear |
|o +----------------------+------------------------------------------------+
|n | Now playing          |    Title     Artist   Album   Mood  Rating Len |
|t |  [cover] Title       |  1 Song one  Band     Record  ||||| ****  4:12 |
|e |          Artist      | (2) Song two Band     Record  ||||| ***   3:18 |
|x |          ****        |  3 Song three                                  |
|t |  Score 88  Played 41 | [] Song four   (stops after this one)          |
+--+ Favorite tracks by.. |                                                |
|C | Other albums by ...  |                                                |
|P |                      | 15 tracks                    1 hour 4 minutes  |
+--+----------------------+------------------------------------------------+
| |< (>) >|   Title, Artist                          1:16 of 4:12  shuf rep|
|             [============ moodbar seek slider ============]       (Alex) |
+--------------------------------------------------------------------------+
```

- A vertical tab strip on the left edge switches the sidebar between Context,
  Collection, and Playlists. One is visible at a time.
- The sidebar is about 370 px wide. On desktop its edge can be dragged.
- The playlist takes the rest and shows every column that fits. Columns can be
  chosen and are remembered per device.
- Below about 1000 px (iPad in portrait), the same layout has a narrower sidebar
  and the playlist drops to two-line rows.

### 4.2 Phone

One pane at a time with a bottom bar: Context, Collection, and Playlist. Saved
and smart playlists open from the Collection pane's header. The player stays
above the bottom bar with the title, previous, play, next, and the moodbar.
Shuffle and repeat are in the playlist footer.

### 4.3 Touch

Nothing may depend on hover or right-click. Targets are at least 40 px high.

| Action | Touch | Mouse and keyboard |
|---|---|---|
| Play a playlist row | Tap | Double-click, or Enter |
| Row actions: play next, queue, stop after, rate, move, remove | Three-dot button | Same, or right-click |
| Rate a playlist row | Tap a star in the Rating column, or in the three-dot menu | Same, and in half stars |
| Select several rows | "Select" in the menu, then tap | Ctrl or Shift and click |
| Reorder | Drag by a handle in select mode | Drag the row |
| Add from the collection | Tap to open, plus button to append | Double-click appends, or drag |
| Seek | Drag on the moodbar | Click or drag, arrow keys |

Collection actions are Append, Play next, Queue, Play now, and Replace playlist.
All of them act on the working playlist. Play next inserts after the current track
and puts it at the front of the queue, so it also goes before a shuffled order. Play
now inserts after the current track and starts it.

### 4.4 Style

- Blue context boxes with solid header bars, vertical tabs, and striped rows,
  all from 1.4. No KDE or Amarok artwork, icons, or logos.
- One accent, a fig purple, used only for what is playing and for the play
  button.
- Tokens: ink `#1b2840`, paper `#ffffff`, stripe `#eef3fa`, context `#d9e5f4`,
  bar `#4470a8`, fig `#8a2a5b`, star `#d99a00`.
- Type: Verdana, then DejaVu Sans. It matches the era, stays readable at 13 px,
  and ships with iPadOS and Windows.
- Text meets WCAG AA contrast, focus is visible, and reduced motion is honored.

## 5. Architecture

```text
Browser (Preact, TypeScript)              Container
+------------------------------+   HTTP   +----------------------------------+
| player engine, play order,   | <------> | FastAPI: API, audio, static files|
| queue, event outbox          |          |   |            |                 |
| sidebar, playlist, context   |          | SQLite     job worker (1)        |
+------------------------------+          |   |         scan, moodbar, covers|
                                          | /data      ffmpeg, numpy         |
                                          | /music (read-only)               |
                                          +----------------------------------+
```

- Python 3.12 or later, FastAPI, SQLite in WAL mode, mutagen, ffmpeg, numpy,
  httpx, and Pillow for resizing covers. No ORM.
- TypeScript, Preact with signals, and Vite. No component library. Lists longer
  than a screen are virtualized.
- One container and one server process. Background work runs in a child process
  at low CPU and I/O priority, so it can be stopped without affecting playback.
- `/data` holds the database, covers, moodbars, and the transcode cache.

### 5.1 Registries

These files are append-only, one entry per line, so parallel work does not
collide. All exist from the scaffold on.

| Registry | Contents |
|---|---|
| `src/fig/api/registry.py` | API routers |
| `src/fig/providers/registry.py` | Lyrics, wiki, and cover providers, in order of preference |
| `src/fig/jobs/registry.py` | Background job handlers |
| `web/src/sidebar/registry.ts` | Sidebar tabs |
| `web/src/context/registry.ts` | Context tabs |
| `src/fig/migrations/NNNN_name.sql` | Schema changes. Numbers are assigned in the plan |
| `CHANGELOG.md`, README feature table | One line per feature |

## 6. Data

### 6.1 Library

`tracks` is one wide row per file, as in the reference: path relative to the
library root (unique), size, mtime, tags, sort tags, technical properties,
MusicBrainz IDs, and the stored fallbacks `effective_albumartist`,
`effective_originalyear`, and `compilation_effective`. It also has `added_at`,
`missing_since`, and `content_key`.

**Scanning**

- Runs at startup, every 30 minutes (configurable), and on request.
- Walks the whole tree and compares size and mtime for every file. Directory
  mtimes are not trusted, because tag editors rewrite files in place.
- Only new or changed files are opened. A file that cannot be read is recorded
  with its error and skipped, and the scan goes on.
- Commits in batches, so a long first scan is usable while it runs.

**Never losing history**

- Track rows are never deleted by a scan. A file that is gone gets
  `missing_since` and is hidden.
- If the library root is missing, unreadable, or has no audio files while the
  database has tracks, the scan stops and changes nothing. The interface says
  the library is unavailable.
- A new path is matched to a missing track before a new row is made: first by
  `content_key` (a hash of the size plus the first and last 64 KiB), then by a
  unique match on artist, album, title, and track number with a length within 2
  seconds. The row keeps its ID, so statistics and playlists follow the file.

**Compilations** follow the reference rule: the tag, or more than one effective
album artist for an album in one directory.

**Art** is found in this order: embedded, an image in the folder (`front`,
`cover`, `folder`, `album`, then the largest), then a cover provider. Covers are
stored in `/data` by content hash, at most 1000 px, with 300 px and 64 px
versions.

### 6.2 Profiles, statistics, and playlists

| Table | Purpose |
|---|---|
| `profiles` | Name, color, and an optional email for matching an Access login |
| `stats` | Per profile and track: play count, skip count, score (real), rating, first and last played |
| `plays` | Every play and skip: profile, track, time, fraction, and a client event ID |
| `playlists` | Saved, per profile: name, order, kind (static or smart), rules, and a revision number |
| `playlist_items` | Playlist, position, and track |
| `device_state` | Device ID, profile, and the last working state |

Shared by everyone: tracks, covers, lyrics, wiki text, and moodbars.

Per device, in browser storage: the chosen profile, visible columns, streaming
quality, and whether the device is shared. Also per device, but kept separately
for each profile: working playlist, play order, queue, stop-after marker,
and position.

Safari may clear a site's browser storage after a week without a visit, so the
client also copies the working state to the server, in `device_state`. The
device is recognized by a random ID in a cookie set by the server. No other
device reads that copy.

**Shared devices.** Choosing a profile on a new device also asks whether the
device is used by one person or shared. A shared device asks who is listening
when it is opened after 30 minutes without playback. A personal device keeps its
profile. Either way the current profile is always visible in the player, and
switching stops playback and brings back that person's own queue and position.

**Saving over a newer version.** A saved playlist has a revision number, and the
working playlist remembers which one it was loaded from. If the saved copy has
changed since, on another device, Save asks whether to replace it or save under
a new name. Nothing is merged.

### 6.3 Score and counting

Score uses the Clementine formula in the survey, stored as a real number and
shown rounded. A track with no plays or skips shows no score.

- **A play** counts when the listener has heard half the track, limited to
  between 31 seconds and 4 minutes. A track shorter than 31 seconds counts when
  it ends.
- Heard time is actual listening, so seeking neither adds to it nor resets it.
  This differs from the reference, whose seek handling can count twice.
- **A skip** counts when the listener moves on before a play was counted, with
  more than 5 seconds heard and more than 5 seconds left. `p` is position
  divided by length.
- One listen gives at most one event.
- Events wait in an outbox on the device until the server accepts them. The
  event ID makes a repeat harmless.

Rating is 0 to 5 stars in halves, or unrated, and is never changed by fig itself.

## 7. Playback

### 7.1 Choosing a stream

The client asks the browser which formats it can play and sends that with the
request. The server answers with the original file if the browser can play it and
the quality setting allows, and otherwise with a transcode.

| Setting | Meaning |
|---|---|
| Automatic (default) | Original at home, smaller through the tunnel |
| Original | Original whenever the browser can play it |
| Smaller | AAC at 160 kbps, unless the original is a playable lossy file at or below 192 kbps |

"Through the tunnel" means the request carries Cloudflare's headers (section 9).

### 7.2 Transcoding

- ffmpeg writes a complete AAC file in an M4A container to the cache, which is
  then served with range requests like any other file. A partly written file is
  not served, because Safari needs correct lengths and ranges.
- The client asks for a stream to be prepared and polls until it is ready, so no
  request is held open near Cloudflare's 125 second limit.
- The next track in the play order is prepared while the current one plays, so
  the wait only affects a track started by hand.
- One transcode runs at a time, ahead of background jobs, which pause for it.
- The cache is limited to 1 GB by default and drops the least recently used
  files.
- If the wait for a five minute track on the real host is more than about 5
  seconds, serving in segments (HLS) becomes a follow-up issue. It is not built
  in advance.

### 7.3 The player engine

The engine sits behind one interface, so the rest of the interface never touches
an audio element. The first version uses one audio element and changes its source
when a track ends, which is the most widely proven way to keep playing on a
locked iPhone or iPad. It does not use Web Audio.

While a track plays, the client downloads the next one in full and holds it in
memory, so a network drop at the track change is not heard. It holds one track
at most, drops it when the play order or queue changes what comes next, and
skips the download above 100 MB, where it falls back to streaming. A download that
breaks off, or that nothing arrives from for 15 seconds, is made again, at first
after 1 second and later every 30.

A track that was not in memory when it started is streamed. Once there is enough of
it in hand, and the browser does not have the rest, the client downloads a copy of
it before the next track, and plays on from the copy if the stream breaks off. Such
a track can take up to twice its size in data.

Media Session supplies title, artist, album, cover, position, and the play,
pause, previous, next, and seek actions.

On iOS, web pages cannot set the volume, so the volume control is hidden where
setting it has no effect.

If a stream fails, the engine retries at the same position, after 1, 2, 4, 8, and
15 seconds and then every 15, until 10 minutes after the last sound. Then it shows
what is wrong and a Retry button. Looking at fig again, or a network that comes
back, starts the next try at once. The 10 minutes go by the clock, so that a page
that slept in a pocket does not start to play an hour later. The same holds for a
song that cannot be asked for between two songs. A file the browser
cannot decode is retried once as a transcode, then skipped with a message.

### 7.4 Device test

A page at `/lab/playback` plays short generated tracks and logs what happens with
the screen locked: one element changing source, the same with a track already
held in memory, the same with the network turned off before the change, two
elements alternating, and Media Session controls. The owner runs it on a real
iPad and iPhone early on. If a track held in memory does not play while locked,
the engine streams instead and the limit is documented.

The result decides how gapless is built. If two elements work while locked,
gapless uses them. If not, it applies only where it does work, and the interface
does not promise more. Small gaps between tracks are acceptable until then.

**On computers**, where there is no locked screen, two elements take turns. The next
track is opened in the second one as soon as it is in memory. It is started by the
clock, because the event for the end of a track comes a little after its last sound.
If the length of a file cannot be trusted, as with an MP3 that does not state it,
the event starts it. If the browser refuses the second element, the first one goes
on alone. Phones and tablets use one element until their row in
`docs/playback-lab.md` says that case 4 works.

### 7.5 Play order

- The play order is a list separate from the visible rows, so shuffle never moves
  them.
- The next track comes from the queue, then the play order, then the repeat mode.
  A queued track that the play order would have played next anyway plays once.
- Repeat: off, track, album, and playlist. Shuffle: off, tracks, and albums.
- Starting shuffle puts the current track first. Added tracks land at random
  positions after it. Previous follows what was really played, and restarts the
  track if it is more than 5 seconds in.
- Stop-after marks one row and clears itself when used.
- Sorting by a column reorders the playlist itself, as in 1.4. Sort, clear,
  remove, move, and add can be undone on the device, up to 20 steps.

## 8. Features

### 8.1 Collection and filter

- Group by up to three levels from: album artist, artist, album, year and album,
  year, genre, and composer. Presets are Artist / Album, Album artist / Album,
  Genre / Artist / Album, and Year / Album. Default: album artist, then album.
- Letter dividers, leading articles ignored in sorting, and compilations under
  Various Artists.
- The server returns one level at a time.
- The filter bar uses the reference grammar: words, quotes, `OR`, parentheses,
  `-`, `column:value`, and comparisons such as `year:>=1990`, `rating:>3`, and
  `length:<4:00`. It is compiled to parameterized SQL. Incomplete input never
  causes an error.
- The playlist has its own plain text filter, applied in the browser.

### 8.2 Playlists

- There is one working playlist per profile on each device, as in 1.4. It
  survives closing the browser.
- Saved playlists are in the Playlists sidebar tab. Opening one replaces the
  working playlist, and it can also be appended or queued. Replacing can be
  undone.
- Changes to the working playlist, including sorting, never touch the saved copy.
  The header shows the name it was loaded from and "(changed)" when they differ.
  Save updates that playlist, and Save as makes a new one.
- Saved playlists can be renamed, reordered, and deleted after a confirmation.
- Smart playlists follow the reference model: match all, any, or everything, with
  terms of field, operator, and value, plus a sort and a limit. Each new profile
  starts with Favorite tracks (by score), Most played, Never played, Last played,
  and Newest tracks.
- Opening a smart playlist fills the working playlist with its current matches,
  which can then be edited or saved as a normal playlist. Its rules are changed in
  a separate editor.

### 8.3 Context: Music

- Now playing: cover, title, artist, album, year, rating (editable), score, play
  count, and first and last played.
- Favorite tracks by this artist: the top 10 for the profile by score, then
  rating, then play count. Hidden if there are none.
- Other albums by this artist, newest first, each expandable to its tracks.
- With nothing playing: recently played, newest albums, and favorite albums. 1.4
  had a similar start page.

### 8.4 Context: Lyrics

- Order: embedded tag, `.lrc` beside the file, `.txt` beside the file, then
  LRCLIB. Local synced lyrics are preferred over local plain lyrics.
- LRCLIB is asked for an exact match, then searched as Clementine does.
- Synced lyrics highlight and follow the current line. Tapping a line seeks to it.
  Scrolling by hand pauses following for 5 seconds.
- An instrumental track says so.

### 8.5 Context: Wiki

- Sub-tabs for Artist, Album, and Title.
- With a MusicBrainz ID, Wikidata is searched directly for the matching property
  (P434 for an artist, P436 for a release group). Its Wikipedia link gives the
  article. MusicBrainz itself is not called.
- Without one, or for titles, Wikipedia is searched. For an album or title, a
  result is accepted only if its text mentions the artist. No article is better
  than a wrong one.
- Shows the summary, thumbnail, a link to the article, and the CC BY-SA
  attribution. The summary call is in one function, because Wikimedia is
  retiring the service historically behind it.
- The language is English, set by one configuration value.

### 8.6 Moodbar

- The builder is ported as described in the survey: native sample rate, mono, 128
  bins, 24 Bark bands, and the reference normalization. Output is 3000 bytes.
- The decoded stream is processed in blocks, so memory does not grow with track
  length.
- An existing `.mood` file beside the track is used if its length is a non-zero
  multiple of 3.
- One moodbar is built at a time at low priority: the current track first, then
  the next track, then the rest of the library.
- The browser draws it with the five reference styles, chosen per profile. The
  seek bar is plain blue until the moodbar arrives.

### 8.7 Providers

Lyrics, wiki, and covers share one interface: given a track's details, return
found, not found, or try later with a delay.

- Results are cached in the database: found with no expiry, not found for 30 days.
  "Try later" is not cached as an answer.
- Each provider has its own rate limit and honors `Retry-After`. MusicBrainz is
  limited to one request per second.
- Requests identify fig by name, version, and repository URL, and carry nothing
  about the listener.
- Text from providers is treated as plain text and never inserted as HTML.
- All providers can be turned off with one setting.

The v1 cover provider is the Cover Art Archive, by release or release group ID.
Without an ID, a MusicBrainz search must match artist and album exactly after
normalizing case and punctuation.

## 9. Access and security

- **Home:** devices use the LAN address directly, at full quality, and choose a
  profile from a list.
- **Away:** a Cloudflare Tunnel hostname with Access in front. The Access email
  selects the matching profile the first time a device is used. If none matches,
  the list is shown.

Profiles are a convenience, not a security boundary. Access protects the app from
the outside, and the LAN is trusted.

**Telling the two apart.** The tunnel connects from inside the network, so the
source address proves nothing. A request with any Cloudflare header must carry a
valid Access token: signature, audience, issuer, and expiry are checked against
the team's published keys. Without one it gets 403, even if Access was
misconfigured. A request with no Cloudflare header is treated as local. The app
must never be exposed by port forwarding, and the README says so.

**Other rules**

- Requests are accepted only for configured host names, which blocks DNS
  rebinding. Changes need a custom header, which blocks cross-site requests.
- Audio and covers are requested by ID, never by path. A resolved path must stay
  inside the library root.
- ffmpeg gets an argument list, never a shell string, and may only read local
  files. Jobs have time limits.
- The container runs as an unprivileged user with a read-only root filesystem and
  a memory limit.

**An expired login.** API calls send the header that makes Access answer 401
instead of redirecting, where that option is enabled. Audio elements cannot send
it, so the client makes a small API call before loading a track. On a 401, or a
redirect to the login page, the current track plays on from its buffer and a
banner asks the user to sign in again.

### 9.1 Cloudflare and long audio streams

- **Terms.** Cloudflare's [service terms][cf-terms] let it limit its CDN for sites
  serving "a disproportionate percentage" of audio files without a paid service.
  Its [documentation][cf-video] applies this to public tunnel hostnames on Free,
  Pro, and Business plans, and exempts private network routes. A few listeners at
  160 kbps is small, but the risk is real and is Cloudflare's to judge.
- **Mitigation.** At home, audio does not touch Cloudflare. Away, the smaller
  stream is the default. Audio is sent as `private`, so it is not cached.
- **Timeouts.** The [limit][cf-limits] is 125 seconds without a response.
  Files are complete before they are served, so this should not be reached.
- **Fallback.** Tailscale to the same app. Those requests have no Cloudflare
  headers and are treated as local. The README describes the setup.

**Known limitation.** The home and tunnel addresses are separate sites to a
browser, so per-device settings and the queue are separate too. A phone that
always uses the tunnel address sends audio through Cloudflare even at home. One
address for both needs local DNS and a certificate, which is left for later.

[cf-terms]: https://www.cloudflare.com/service-specific-terms-application-services
[cf-video]: https://developers.cloudflare.com/fundamentals/reference/policies-compliances/delivering-videos-with-cloudflare/
[cf-limits]: https://developers.cloudflare.com/fundamentals/reference/connection-limits/

## 10. Deployment

- One image, built in stages, published by GitHub Actions to the GitHub container
  registry on a version tag. ffmpeg comes from the distribution.
- A compose file with `/music` mounted read-only, a `/data` volume, a 512 MB
  memory limit, and an example environment file. Real values stay in a
  git-ignored file.
- A health endpoint reports the version, the database, and whether the library is
  readable.
- `/data` is backed up by copying it after SQLite's online backup command, which
  the README documents. Covers, moodbars, and transcodes can be rebuilt.
- Migrations run at startup, after an automatic copy of the database.

## 11. Quality

- Gate: pytest, `ruff check`, `ruff format --check`, mypy, and for the frontend
  eslint, `tsc --noEmit`, and vitest. One command runs all of it locally.
- Tests never need a real library or the network. A script generates short audio
  files with ffmpeg: MP3, FLAC, Ogg Vorbis, Opus, AAC, ALAC, and WAV, with and
  without tags, one with an embedded cover and lyrics, a compilation, MusicBrainz
  IDs, and `.lrc` and `.mood` sidecars. They are not committed.
- The moodbar builder is tested against a slow, literal translation of the
  reference loops, on the same samples. The two must produce identical bytes.
- Provider tests use recorded responses.
- A Playwright smoke test plays a fixture track in Chromium and WebKit. It does not
  replace the test on a real iPad.
- CI fails if a tracked file matches the `PRIVACY_DENYLIST` secret, or contains a
  private network address. It prints the file and line, never the match. It is
  skipped with a notice where secrets are not available.

Targets, for a library of 15,000 tracks on the real host:

| Measure | Target |
|---|---|
| Opening a collection level, or a filter result | Under 300 ms |
| Starting an original file at home | Under 1 second |
| Rescan with nothing changed | Under 1 minute |
| Server memory when idle | Under 200 MB |

## 12. Needs the owner

- Create the GitHub repository and set the `PRIVACY_DENYLIST` secret.
- Mount the library read-only into the container host.
- Set up the tunnel hostname, the Access policy, a long session length, and the
  option to answer 401 for expired sessions.
- Run the device test, and the listening tests on real hardware.

## 13. Left to the builder

Module layout below the registries, API shapes, exact column types and indexes,
the virtual list, the icon set (drawn for fig or under a compatible license), and
the wording of messages.
