# Changelog

One line per change, added at the end of this file. The oldest release comes first.

## 0.1.0 - 2026-12-23

- Project scaffold: server, database migrations, health check, frontend build, checks, CI, and container image.
- Library and profile tables, and `GET /api/tracks`.
- Working playlist and play order: queue, stop-after, repeat, shuffle, sorting, and undo, as pure functions for the player.
- Frontend shell: the layouts for desktop, tablet, and phone, the API client, and the shared lists, menus, stars, and messages.
- Saved playlists API, and a server copy of each device's working state.
- Play and skip recording, scores, ratings, and the Music context API.
- Filter language: the collection filter grammar, compiled to parameterized SQL, ignoring case and accents.
- Listen tracking, the play event outbox, and device state sync in the web client.
- Tag reader: tags, technical properties, embedded covers, and lyrics from audio files.
- Provider interface and cache for lyrics, wiki, and cover lookups, with rate limits and safe redirects.
- Player engine: one audio element with retries, the next track held in memory, and a check of the formats the browser can play.
- Moodbar builder: a numpy port of the reference, and decoding with ffmpeg.
- Collection browsing API: the library grouped by up to three levels, one level at a time, with the filter.
- Request security: Cloudflare Access tokens for tunnel requests, allowed host names, a required header on changes, and security headers.
- The Music context tab: the playing track with an editable rating, favorite tracks and other albums by the artist, a start page when nothing plays, and `GET /api/albums/{trackId}/tracks`.
- Release workflow for version tags, a compose file, and the install, remote access, and backup guides.
- Lyrics and Wiki context tabs: synced lyrics that follow the song and seek on a tap, and Wikipedia on the artist, album, and song.
- Profiles API: list, create, rename, recolor, and delete profiles. Names are unique, an Access email picks the matching profile, and the email is never returned.
- Background jobs: a queue in the database and one low-priority worker process, which waits during a transcode, retries failures, and is replaced if it dies.
- Playback lab page at `/lab/playback`, to test locked screen playback on a real iPad and iPhone.
- Smart playlists API: rules compiled to parameterized SQL, a preview, and five ready-made lists for each profile.
- Moodbar seek bar and row thumbnail, ported from Strawberry's renderer with its five styles.
- Collection pane: the library as a tree grouped up to three levels, with a filter, and append, queue, play now, replace playlist, and drag to the playlist.
- Profiles and settings: choose who is listening, shared devices, and settings for streaming, the moodbar, the profile, and the library.
- Local covers: art from the file or its folder, at `/api/covers/{trackId}`.
- Lyrics API: synced and plain lyrics from tags, from `.lrc` and `.txt` files beside a song, and from providers.
- Player engine: one audio element with retries, the next track held in memory, and a check of the formats the browser can play.
- Moodbar builder: a numpy port of the reference, and decoding with ffmpeg.
- Collection browsing API: the library grouped by up to three levels, one level at a time, with the filter.
- Moodbar storage and jobs: `GET /api/moodbar/{trackId}` builds a moodbar in the background, uses a `.mood` file beside the track first, and a backfill job builds the rest.
- Wiki: a Wikipedia summary of the artist, album, or title at `/api/wiki/{trackId}`, shown only when it is clearly the right article.
- Playlists tab: saved and smart playlists to open, append, queue, rename, and delete, and a smart playlist editor with a live preview.
- LRCLIB lyrics: an exact match, then a strict search, for songs without lyrics of their own.
- Missing covers are fetched in the background from the Cover Art Archive, once per album.
- Streaming: original files with range requests, and AAC conversion with ffmpeg, one track at a time, in a cache with a size limit.
- Library scanner: finds new, changed, moved, and missing files at startup, on an interval, and on request, without losing history when the share goes away.
- The player: a bar with the moodbar, shuffle, repeat, and volume, the next song prepared ahead, lock screen controls, and a playlist and position that come back after a reload or a change of profile.
- Playlist pane: the working playlist with chosen columns, sorting, a filter, select mode, drag to reorder and from the collection, Undo, and Save and Save as.
- One shared plus button and menu for the Collection pane and the Music tab.
- Tracks and albums in the Music tab can be dragged to the playlist with a mouse.
- Move up and Move down in a playlist's menu reorder the saved and the smart playlists.
- Settings can remove a saved email, from home.
- The Collection pane loads its tree again after a scan finishes, with the same branches open and the same scroll position.
- LRCLIB lyrics: an exact match, then a strict search, for songs without lyrics of their own.
- Missing covers are fetched in the background from the Cover Art Archive, once per album.
- Streaming: original files with range requests, and AAC conversion with ffmpeg, one track at a time, in a cache with a size limit.
- Library scanner: finds new, changed, moved, and missing files at startup, on an interval, and on request, without losing history when the share goes away.
- On a phone, messages appear above the player and the playlist's footer, and no longer cover their buttons.
- Browser smoke test: `make smoke` and a CI job play generated songs in Chromium and WebKit, at iPad and phone sizes, against the real server.
- One request at a time to each music site, and one image decoded at a time, now hold for the web server and the background jobs together.
- Play start: each play and skip records when its sound first moved (startedAt), stored as a whole number that is never later than its time; events from before it are still sent.
- Endless playlist state: a smart playlist that keeps 5 played and 15 upcoming songs, remembers the last 1,000 it added, and gives back the playlist it replaced, as pure functions for the player.
- API for searching the library, listening history, and, with `FIG_MCP_SECRET`, the profile of a signed-in email, for the MCP service.
- Smart playlists API: `POST /api/smart/{id}/next` picks the next songs for playing a playlist endlessly.
- Chosen covers: the server can take an image for a whole album, which then wins over any other and outlives rescans, moved folders, and edited tags, and it lists the cover of every album. `docs/backup.md` says how to keep the images.
- Dark theme: Settings, This device, has Automatic (the default), Light, and Dark, and meter fills are a little darker in light, so that they can be told from their track.
- Play endlessly, in the menu of a smart playlist: the list is topped up as it plays, with Refill, Stop adding, and Go back to the playlist it replaced.
- Covers screen, from Settings and from Change cover: find albums without a cover, pick one found online or upload an image, go back to automatic, and look for all missing covers.
- ListenBrainz: the server sends the plays of a listener who connected an account, from then on, and earlier ones only when asked (`/api/listenbrainz`). The settings box follows.
- ListenBrainz settings: connect a profile with a user token, see what waits to be sent, send past plays if you wish, and disconnect.
- Browser smoke test for the endless playlist, an uploaded cover, and the contrast of text in both themes. Fixed: the placeholder text of fields was hard to read in the dark theme.
- Finding covers: a search of MusicBrainz for an album with candidates to choose from, and a lookup of all albums that lack a cover, which runs in the background, shows its progress, can be stopped, and starts only when somebody asks for it.
- MCP service, in `mcp/`: Claude can search the library and read the plays and playlists of the listener who signed in, and can save a new playlist if that is turned on.
- MCP service container: `fig-mcp`, off unless the compose profile `mcp` is on, released with the same version as fig, and a [guide](docs/mcp.md) to setting it up behind Cloudflare Access.

## 0.2.0 - 2026-12-24

- Rating in the playlist: tap a star of a row, or the stars that are now in its three-dot menu. A tap no longer has to go through a separate bar.
- Install guide: what to do when Docker in an LXC container cannot set memory limits.
- Gapless playback on computers: the next song is opened in a second audio element and started by the clock. Phones and tablets keep one element until a test on a real one shows that two work while it is locked.
- ha-deploy: a manifest, a build, and an OpenRC service to run fig without Docker, a CI rehearsal of a deploy and a rollback, and the running commit in `/api/health`. See [docs/ha-deploy.md](docs/ha-deploy.md).
- Smart playlist editor: opening it no longer takes the focus from a field that is touched at once, which on a slow device could lose what was typed.

## 0.3.0 - 2026-12-25

- Moodbars: each one is summed up in 16 numbers, to compare songs by their colors. Those built before are filled in after the next library scan, without reading the music.
- Similar songs API: `POST /api/similar/next` picks songs from the library that go with the songs of a playlist, by artist, genre, years, saved playlists, plays, and moodbar, and says why.
- Similar songs, the playlist's side: a list can go on endlessly with songs like its own, or take a few once, and each picked song keeps the reasons for it. Pure functions for the player; the menu follows.
- Similar artists: with `PUT /api/similar/settings`, similar songs also use which artists the same people listen to, from ListenBrainz. It is off at first, holds for the whole house, and sends artist names, album titles, and MusicBrainz IDs, and nothing about who listens. The switch in Settings follows.
- Similar songs in the playlist: its new three-dot menu adds 15 songs like those in the list, or keeps playing similar ones without an end, and **Why this song?** in the menu of a picked song gives the reasons.
- Settings: **Use similar artists from ListenBrainz**, under Library. It is off at first, says what is sent, and is disabled where online lookups are turned off.
- Browser smoke test: it adds similar songs and takes them back, reads why a song was picked, plays an endless list of similar songs through three song changes, goes back, and checks the switch for similar artists where lookups are off.
- Similar songs: `scripts/measure_similar.py` measures on a copy of the database how well each signal picks, and prints only shares, for the weights to come from.

## 0.4.0 - 2026-12-25

- Moodbars in the playlist appear by themselves once they are built: a row on screen asks again, ever less often, until it has one or there is none.
- Home screen app: a manifest and a fig icon, so that fig can be added to a home screen and open without the browser's bars, with its screens kept clear of notches and home indicators. See [docs/home-screen.md](docs/home-screen.md).
- Sleep timer: a moon button beside shuffle and repeat stops the music after 15, 30, 45, or 60 minutes, always at the end of a song, or at the end of this one. Fixed on the way: menus at the left of a phone's screen opened partly outside it, and a long title cut off the position in the player bar.

## 0.4.1 - 2026-12-26

- Fewer dropouts away from home: a download of the next song that a dead spot breaks off is made again, a song that streams gets a copy in memory to go on from, and music that stopped for want of a network goes on by itself for up to 10 minutes, where it stopped trying after about 30 seconds before.

## 0.5.0 - 2026-12-29

- CI: every GitHub Action is pinned to the commit of its release, and Dependabot keeps the actions, the Python and web dependencies, and the container base images current, in one pull request per ecosystem each Monday.
- Radio lab: a page at `/lab/radio` that tests what a device does with a live stream while locked, for the internet radio to come. See [docs/radio-lab.md](docs/radio-lab.md).
- Radio lab: cases 6 to 8 try 30 seconds of sound in reserve, silence during a break, and both, for a loss of Wi-Fi with the screen locked. The results from an Android phone are in the document.
- Internet radio: the design says how a break is bridged, after the trials on two phones, and the plan has its seven tasks.
- Internet radio: the player for stations, beside the one for songs. It joins again by itself after a break, goes on where the sound broke off, and plays a clip that nobody hears until the sound is back. The lock screen, the media keys, and the sleep timer act on whichever of the two is in use. It has no screens yet.
- Internet radio, the first part: the server can open a station by its address, and never one inside the house. Nothing uses it yet.
- Internet radio, the second part: the server keeps one list of stations for the house, and tries an address before it adds it. There is no screen for them yet.
- Internet radio, the third part: the server plays a station to everyone who listens from one connection, keeps its last two minutes so that a break can go on where it was, and knows the names of the songs. There is no screen for it yet.
- Internet radio: a Radio tab with the stations of the house, to play, add by address, rename, move, and remove with Undo. The player bar shows the station, the song's name, and Live, with the last 20 names a tap away. Radio that plays counts as listening for the question who is listening.
- Internet radio: a search of the Radio Browser station directory in the Radio tab, to add a station with one tap. The words searched for leave the house when the search is sent, and what is played is never reported. See [docs/radio.md](docs/radio.md).
- Internet radio: a browser test plays a made-up station through a broken connection, on a server from which nothing can leave the machine, and the docs say what radio uses and what it cannot do.
- Internet radio: the documents have the first result with a real station, on a locked Android phone that lost its network twice.

## Unreleased

- ha-deploy: the guide says how to keep the Docker install up to date with it, beside the way without Docker. See [docs/ha-deploy.md](docs/ha-deploy.md).
- Web: Vite 8.4.6. Dependabot proposes each new major version of a web package by itself, and none that the linter cannot read.
- CI: the Python tests also run on 3.15, which the container images use now.
- Settings has an Install button, where the browser offers to install fig as an app, and says what to do where it does not. See [docs/home-screen.md](docs/home-screen.md).
- Play next, in the menus of the collection, the music tab, the playlists, and the playlist's rows: it goes before everything that is queued, and before a shuffled order. Fixed: a queued song that was next in the list anyway played twice in a row.
