# Changelog

One line per change, added at the end of this file.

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
