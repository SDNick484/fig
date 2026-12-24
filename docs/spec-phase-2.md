# fig phase 2 design

Status: proposed, 2026-12-23
Builds on: [the v1 design](spec.md). Its sections still hold unless this document
says otherwise. Formulas and reference files are in the
[reference survey](reference-survey.md).

## 1. Intent

v1 plays music the Amarok 1.4 way. Phase 2 adds what the owner would miss after
the first few weeks: a playlist that never runs out, a screen that is kind to the
eyes at night, a way to fix a missing or wrong cover, listening history that is
not locked inside fig, and answers from Claude about the library.

Success looks like this:

- Someone starts "Never played" in the morning, and it is still finding new songs
  at dinner.
- A cover that automatic matching missed is fixed from an iPad in under a minute,
  and no rescan undoes it.
- A listener who connects ListenBrainz never thinks about it again.
- "Make me a playlist of things I loved but have not heard this year" works.

### Scope

| Feature | Section |
|---|---|
| Dynamic playlists | 2 |
| Dark theme | 3 |
| Cover manager | 4 |
| ListenBrainz | 5 |
| MCP endpoint | 6 |

They are built in this order, except the MCP endpoint, which shares little with
the others and can go alongside.

### Not in this phase

- Equalizer, crossfade, and block analyzer. They need Web Audio, which may stop
  playback on a locked iPad. The device test (v1 section 7.4) decides.
- Gapless playback stays in v1's plan, waiting for the same test.
- Last.fm, internet radio, CUE sheets, and importing old statistics.

### Anti-goals

- fig writes to the music library.
- One listener's account, history, or token reaches another listener's.
- Listening history leaves the house without that listener turning it on.
- A new feature costs v1 its small footprint: the server stays inside its 512 MB.

## 2. Dynamic playlists

Any smart playlist can be opened normally, as in v1, or played endlessly.

### 2.1 What the listener sees

```text
| Never played, endless                    [Refill]  [Stop adding] |
|    3  Song three     Band     (played, dimmed)                   |
|    4  Song four      Band     (played, dimmed)                   |
| >  5  Song five      Band     (playing)                          |
|    6  Song six       Band                                        |
|   ... 14 more upcoming                                           |
```

- A smart playlist's menu gets **Play endlessly**. It replaces the working
  playlist and starts playing.
- The replaced playlist is kept for as long as the endless one runs. **Go back**, in
  the header's menu, brings it back with its position, shuffle, and repeat.
- The list keeps up to 5 played songs, the one playing, and 15 upcoming. Each time
  a song starts, the list is topped up and the oldest played songs leave.
- **Refill** replaces the upcoming songs with new picks. **Stop adding** keeps the
  songs that are there and makes it a normal playlist.
- Songs can still be added, moved, queued, and removed by hand. Added songs count
  toward the 15. Playing an upcoming song moves it up to follow the played ones.
- Clear, Replace, and opening another playlist end it. Ending it by any of these, or
  by Stop adding, also drops the kept playlist.
- **Save as** saves the songs on screen as a normal playlist. Save is not offered.

### 2.2 Rules

- fig's picks follow the smart playlist's terms and sort. Its limit is ignored,
  because 15 upcoming songs replace it.
- A pick is never the song playing or one that is upcoming. The last 1,000 songs the
  list added are left out too, until nothing else matches. Then those added longest
  ago come back first, even if a played one is still on screen.
- So a list with few matches is shorter than 15 and goes around. With a single match
  it ends after that song. With none, the list says so and stops adding.
- Shuffle is off and its button is disabled, because the rules set the order.
  Repeat offers off and track. The listener's earlier choices return afterward.
- A top-up is not an undo step. Undo covers changes made by hand since the last song
  change.
- If the server cannot be reached, the list stays as it is, and the top-up is tried
  again at the next song and when the connection returns. How long the sound itself
  lasts is as in v1, where one song is held in memory.
- Editing the smart playlist's rules affects the next top-up. Deleting it acts as
  Stop adding, with a message.

### 2.3 Approaches

1. **The browser keeps the list and asks for more songs (proposed).** The server
   answers one question: the next N matches, leaving these out. It fits v1, where
   the browser runs the playlist, and a song change never waits for a new pick.
2. **The server keeps the list.** It would survive a cleared browser, but v1 has no
   server-side player, and it would be the only playlist that works that way.

The two reference players remember only the last 20 songs, so a random list can
repeat within an hour or two. Remembering 1,000 costs a few kilobytes.

## 3. Dark theme

- Settings, This device: **Automatic** (follows the device, and the default),
  **Light**, or **Dark**. It is per device, like streaming quality.
- The layout does not change. Only colors do. fig's look stays: blue header bars,
  striped rows, and purple only for what is playing and the play button.
- The ground is dark blue, not black. Boxes are raised by a lighter fill and a
  hairline edge instead of shadows.

| Token | Light | Dark |
|---|---|---|
| ink | `#1b2840` | `#e6ecf6` |
| ink-soft | `#52617a` | `#a5b3ca` |
| paper | `#ffffff` | `#131b2a` |
| stripe | `#eef3fa` | `#192336` |
| context | `#d9e5f4` | `#1d2940` |
| chrome | `#c3d2e6` | `#0d1420` |
| line | `#b7c7dd` | `#32425f` |
| bar | `#4470a8` | `#34598c` |
| bar-deep | `#2f5486` | `#294871` |
| fig | `#8a2a5b` | `#a83a72` |
| star, star-edge | `#d99a00`, `#8a6200` | `#f0b93a`, `#f0b93a` |
| focus | `#a35200` | `#ffb86b` |
| warn | `#f2b632` | `#f2b632` |

These were tried on the running app, at iPad and phone size, with a song playing.
All text on those two screens met WCAG AA. What the trial also showed:

- Today `paper` is both the background and the text on blue and purple. It needs
  a second token, `on-bar`, which is white in both themes. In the same way, `fig`
  and `bar` need separate tokens for text, and `warn` one for the text on it.
- Rating stars on the playing row vanish, and score bars are too faint. Both take
  the new tokens.
- A moodbar can be nearly black, so it gets a hairline edge.

Every screen is checked for contrast in both themes by the browser smoke test,
not by eye. Profile colors and moodbar styles stay as they are. A page that opens
dark must not flash white first.

## 4. Cover manager

### 4.1 What the listener sees

A **Covers** screen, opened from Settings, and from "Change cover" in the menu of
an album or of the song that is playing.

- It lists albums without a cover, with a switch to show all albums, and a filter.
- Choosing an album shows its current cover and up to 12 candidates, with the
  title, artist, and year of each. The search text can be changed.
- **Use this** sets the cover for the whole album at once.
- **Upload** takes an image from the device, such as a photo of a record sleeve.
- **Back to automatic** forgets the choice.
- **Look for missing covers** runs v1's automatic matching over every album that
  lacks one. It shows progress and can be stopped. It is never started by itself,
  because it sends the name of each of those albums to MusicBrainz.

v1 already looks up one album when its missing cover is shown elsewhere in fig. The
Covers screen does not: scrolling through hundreds of albums would send them all.

### 4.2 Rules

- A chosen cover wins over one in the file, in the folder, or found automatically.
  Someone looked at it, and the others are guesses.
- It is remembered for each song that was in the album, and a song added to the album
  later takes it too. So it survives rescans, moved folders, edited tags, and an
  album that fig starts to treat as a compilation. If songs with different choices
  end up in one album, the latest choice wins.
- Covers are shared, so a change is seen by every listener. Anyone may change one,
  as with the rest of the library in v1.
- Nothing is written to the music folder. The original image is kept in `/data`
  outside the cover cache, because it cannot be rebuilt, and the backup document
  lists it.
- Uploads go through the checks v1 has for untrusted images: a few formats, 30 MB,
  50 million pixels, one decoded at a time.
- Knowing which albums lack a cover needs a look at every album, which v1 does only
  when one is shown. A low priority job does it after each scan, for albums that
  changed. It reads local files only.
- Candidates come from MusicBrainz and the Cover Art Archive. Their small images are
  fetched by the server, because the page may load images only from fig itself. With
  providers turned off, only Upload is offered.
- fig has two processes, the web server and the job worker, and v1 applies its limits
  in each one alone. One request per second to a provider, and one image decoded at a
  time, must now hold for both together. Someone who is searching goes ahead of the
  lookup of all albums.

### 4.3 Approaches

1. **Search the sources v1 already uses, plus Upload (proposed).** No keys, no new
   service, and Upload covers whatever is not there.
2. **Add more sources,** as the reference players do. Most need a key or an
   account. The provider interface allows it later.

## 5. ListenBrainz

### 5.1 What the listener sees

A **ListenBrainz** box in the profile's settings. It is off until that listener
pastes their own user token.

- On saving, fig checks the token and shows the account name it belongs to.
- Then it asks whether to send past plays too, with their number. The default is no,
  and it can be done later. Past plays are all those from before this connection,
  including any made while disconnected.
- The box shows the last time a play was sent, how many wait, and any problem in
  words, such as "ListenBrainz refused the token. Paste a new one."
- **Disconnect** deletes the token. Plays already sent stay on ListenBrainz, and
  the text says so.

### 5.2 Rules

- fig sends a play when it counts by v1's rule. Skips, scores, and ratings are not
  sent, and neither is the song playing right now.
- Sent: title, artist, album, length, MusicBrainz IDs from the tags, when the song
  started, and that fig sent it. Not sent: the listener's name in fig, the device,
  file names, or addresses.
- ListenBrainz wants the time a song started. v1 records when a play counted, so
  play events gain a start time. For past plays it is estimated by taking off the
  listening time that a play needs.
- The server sends, not the browser, so it works when the device is asleep.
- A play is marked as sent to that account only after ListenBrainz accepts it. It is
  then never sent there again, also after disconnecting and connecting again. A
  different account starts with nothing sent, and gets past plays only if asked.
- If the connection breaks before the answer, the play is sent again with the same
  start time. Their documentation does not say how repeats are handled, so this is
  tried on a real account before release.
- Failures are retried with growing delays, up to a day apart, for as long as it
  takes. Their limits are followed: at most one request per second, up to 1,000
  plays in each, and the reset time they give. A refused token stops sending until
  it is replaced. One play they refuse does not hold up the rest.
- The token is stored in fig's database, because the server must use it. No
  request returns it, no log line holds it, and the documentation says that
  backups contain it.
- With providers turned off, nothing is sent, and the box says why.

Because profiles are not a security boundary (v1 section 9), someone at home could
open another profile and connect or disconnect an account. They cannot read the
token.

### 5.3 Approaches

1. **The server sends from the play history (proposed).** v1 already stores every
   play once, so there is nothing to lose or count twice inside fig.
2. **The browser sends.** Simpler, but it needs the token on each device and stops
   when the page sleeps.

## 6. MCP endpoint

### 6.1 What it can do

| Tool | Does |
|---|---|
| `search_library` | Finds songs by the filter bar's text, or by a smart playlist's rules, which also know when a song was last played |
| `get_listening` | What this listener played, by period: songs, artists, albums, and counts |
| `get_track` | One song with its statistics |
| `list_playlists`, `get_playlist` | Saved and smart playlists |
| `create_playlist` | Saves a new playlist from a list of songs |

- `create_playlist` exists only when `FIG_MCP_WRITES=playlists` is set. The default
  is reading only.
- There is no tool that plays, changes, renames, or deletes. fig's browsers run
  playback, so Claude makes a playlist and the listener presses play.
- Answers are capped and paged. Tags, playlist names, and other stored text are
  data, and the server's instructions say so.

### 6.2 Whose data

Each listener sees only their own. Someone connects Claude to the MCP address and
signs in with Cloudflare Access, as for the app. The signed-in email selects the
profile that has that email. If none does, every tool answers with how to set it.
No tool takes a profile as an argument.

The service does not start without its Access settings. There is no mode without
sign-in.

fig itself cannot check that sign-in, because the token is meant for the other
application. The two containers share a secret from the settings file. With it, the
service asks fig which profile has an email, and fig answers nobody else. Without the
secret in its settings, fig does not have that route. As in v1, the home network is
trusted, so this protects the emails and does not make profiles a boundary at home.

### 6.3 How it runs

- A second small container, off by default, in fig's compose file. It holds no
  database and no music, and reaches fig over HTTP on their private network.
- It has its own Access application, so its audience differs from the app's.
- The code is in `mcp/` in this repository, with its own dependencies, so the
  `mcp` package and what it brings stay out of the main container. The Access
  check, logging, and tool helpers are synced copies from `mcp-server-shared`,
  pinned in `mcp/shared.lock`. They are never edited here.
- fig itself gains the play history the tools need as a normal API route.
- Memory limit: 128 MB.

### 6.4 Approaches

1. **A separate service that knows who signed in (proposed).** Claude's connectors
   sign in with OAuth, which Access provides, and other apps by the same owner
   already work this way. Nobody handles a token.
2. **A token for each profile.** This was the first idea. Claude's connectors
   cannot use a plain token, so Access would be needed anyway, and tokens would be
   one more secret to keep.
3. **Inside the main server.** One container less, but the largest new dependency
   would join the process that plays the music, and one address would need two
   kinds of sign-in.

## 7. Changes to v1

- Working playlist state gains the endless list's details. State saved by v1 still
  loads.
- Play events gain an optional start time. A browser that still runs the older
  page keeps working.
- Database changes are new migrations. v1's backup before migrating covers them.
- The backup document gains the chosen covers and a note about the token.

## 8. Quality

v1's section 11 holds. In addition:

- The endless list is tested as a pure function, over long runs: never more than 5
  played, never a repeat while others match, and always 15 upcoming when enough
  songs exist.
- ListenBrainz is tested against a local fake that refuses, stalls, limits, and
  drops the connection after accepting. No test uses the network.
- The MCP service is tested for two listeners: neither can see the other's plays or
  playlists by any tool or argument.
- The browser smoke test gains an endless playlist through several song changes, a
  cover upload, and the dark theme.

## 9. Needs the owner

- A ListenBrainz account and token, for one real run before release.
- For the MCP endpoint: a tunnel route and an Access application.
- A look at the dark theme on a real iPad at night.

## 10. Left to the builder

Module layout, API shapes, column types, job names and priorities, the wording of
messages, and how candidate images are cached.
