# fig

A self-hosted web music player with the Amarok 1.4 way of listening, for iPads,
phones, and desktop browsers. You point it at a folder of music, which it only
reads, and listen in a browser.

fig is inspired by Amarok 1.4. It is not affiliated with Amarok or KDE, and it
uses none of their artwork, icons, or logos.

**Status: 0.5.0.** To run it, see [docs/install.md](docs/install.md).
The design is in [docs/spec.md](docs/spec.md) and
[docs/spec-phase-2.md](docs/spec-phase-2.md), and that of similar songs in
[docs/spec-phase-3.md](docs/spec-phase-3.md). Gapless playback works on computers, and is still
to come on phones and tablets.

> **Never expose fig to the internet by port forwarding.** It trusts the local
> network and has no login of its own. For access away from home, put it behind
> Cloudflare Tunnel with Access, or use a private network such as Tailscale.

## Internet radio

fig can play radio stations beside your own music. The server fetches them, so they also work
away from home. [docs/radio.md](docs/radio.md) says what radio sends and to whom, what it uses,
and what it cannot do.

## Development

You need Python 3.12 or later, Node 24 (or 22.22 and later), GNU make, and
ffmpeg. [uv](https://docs.astral.sh/uv/) is used when it is installed.

```sh
make setup       # .venv with the Python packages, and npm ci in web/
make -j check    # the whole gate
make check-py    # ruff, mypy, pytest, and the private data check
make check-web   # eslint, tsc, vitest, and the production build
make run         # the server on port 8080, reading ./music and writing ./data
make dev-web     # the Vite development server, which proxies /api to port 8080
```

`make smoke` tries the whole app in Chromium and WebKit, against a server of its own
with generated songs, and a made-up radio station. It is not part of the gate. `make setup-smoke` downloads the
browsers first. Playwright builds WebKit for Debian and Ubuntu only, so elsewhere run
`make smoke SMOKE_ARGS="--project='chromium*'"`, and CI does the rest.

`make format` rewrites the Python files, and `make lock` updates both
`requirements.lock` files after a change to the dependencies in a `pyproject.toml`.

The MCP service in [mcp/](mcp/README.md) has its own packages and its own checks:
`make setup-mcp`, and then `make -j check-mcp`.

The private data check fails on a private network address in any tracked file.
Set `PRIVACY_DENYLIST` to a list of words (one per line, or separated by commas) to
check for those too.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `FIG_MUSIC_DIR` | `/music` | The library. Never written to |
| `FIG_DATA_DIR` | `/data` | Database and caches |
| `FIG_ALLOWED_HOSTS` | `localhost,127.0.0.1` | Host names and addresses the server answers to, separated by commas. Include the tunnel host name |
| `FIG_SCAN_INTERVAL_MINUTES` | `30` | Time between library scans |
| `FIG_TRANSCODE_CACHE_MB` | `1024` | Size limit of the transcode cache |
| `FIG_PROVIDERS_ENABLED` | `true` | Lyrics, wiki, cover, and similar artist lookups, sending plays to ListenBrainz, and internet radio |
| `FIG_WIKI_LANGUAGE` | `en` | Wikipedia language |
| `FIG_ACCESS_TEAM_DOMAIN` | unset | Cloudflare Access team domain, as a plain host name such as `<team>.cloudflareaccess.com`. Set it together with the audience |
| `FIG_ACCESS_AUDIENCE` | unset | Audience (AUD) tag of the Cloudflare Access application. Without both, requests from a tunnel are refused |
| `FIG_MCP_SECRET` | unset | A secret of 32 characters or more, shared with the MCP service. Without it, fig does not have the route that service uses |
| `FIG_WEB_DIR` | `web/dist` in a checkout | The built frontend |

## License

GPL-3.0-or-later. See [LICENSE](LICENSE).

## Features

One line per feature, added at the end of this table.

| Feature | Description |
|---|---|
| Screen layouts | A tab sidebar beside the playlist on wider screens, with an edge you can drag from 1000 px, and one pane at a time on a phone |
| Safe access from away | Requests through a Cloudflare Tunnel need a valid Cloudflare Access login. At home, no login is needed |
| Music tab | The playing song with its rating, score, and play counts, more by the same artist, and recent, newest, and favorite music when nothing plays |
| Container install | One image and a compose file, with guides to [installing](docs/install.md), [remote access](docs/remote-access.md), and [backups](docs/backup.md) |
| Lyrics and Wiki | Synced lyrics that follow the song and seek on a tap, and Wikipedia on the artist, album, and song |
| Profiles | Each person has a name, a color, and settings. A profile can be matched to a Cloudflare Access email, which suggests it away from home |
| Playback lab | A page at `/lab/playback` that tests what a device does with audio while locked. See [docs/playback-lab.md](docs/playback-lab.md) |
| Collection | Browse by up to three levels, filter with words and `column:value`, and add to the playlist with a plus button, a menu, a double-click, or a drag |
| Profiles and settings | Choose who is listening, be asked again on a shared device after a break, and set streaming quality, moodbar style, profile details, and library scans |
| Local covers | Cover art from the file or its folder, served at 64, 300, and 1000 px |
| Wiki | A Wikipedia summary and picture for the artist, album, or title, with nothing shown when in doubt |
| Playlists tab | Open, append, play next, queue, rename, or delete saved and smart playlists, and edit the rules of a smart one while you watch what matches |
| Online lyrics | Lyrics from LRCLIB for songs that have none of their own, unless `FIG_PROVIDERS_ENABLED` is `false` |
| Fetched covers | An album without a cover of its own gets one from the Cover Art Archive, unless providers are turned off |
| Playback anywhere | A browser gets the original file when it can play it, and otherwise an AAC copy at 160 kbps. Away from home, large files are converted too, which saves data |
| Library scan | Finds new, changed, and moved music at startup, every 30 minutes, and on request. A renamed folder keeps its history, and a share that goes away hides nothing |
| Player bar | Previous, play, next, and the moodbar as the seek bar, with shuffle, repeat, volume, the lock screen controls, and your playlist and position back, paused, when you return |
| Playlist | Play, queue, rate, and reorder songs, sort by a column, filter, and save the list, with Undo for sorting, removing, clearing, and replacing |
| Drag from the Music tab | Drag a song or an album from the Music tab into the playlist with a mouse |
| Playlist order | Move a saved or smart playlist up or down from its menu |
| Remove a saved email | Settings can clear the address used for remote sign-in, from home |
| Collection after a scan | The tree picks up new music on its own, with your open branches and place kept |
| Dark theme | A dark blue ground for the night, which follows the device or is chosen for it in Settings |
| Endless playlists | A smart playlist can play endlessly: 15 songs are always upcoming, songs can still be added and moved by hand, and Go back brings the earlier playlist back |
| Covers screen | See which albums lack a cover, choose one found online, or upload a photo of the sleeve, also from an iPad or a phone |
| ListenBrainz | Each profile can connect its own ListenBrainz account in Settings, to keep a history of the music played |
| Claude (MCP) | An optional second container lets Claude answer questions about your own library, plays, and playlists, signed in through Cloudflare Access. See [docs/mcp.md](docs/mcp.md) |
| Rate in the playlist | Tap a star in a row's Rating column, or the stars in its three-dot menu, which is the way on a phone |
| Gapless playback | On a computer, a song starts right where the one before it ends. A phone or tablet still has a short gap |
| Install without Docker | On an Alpine host with ha-deploy, fig runs as an OpenRC service and updates itself after each green merge. See [docs/ha-deploy.md](docs/ha-deploy.md) |
| Similar songs | From the playlist's three-dot menu, add 15 songs from your library that go with the list, or keep playing similar ones endlessly. Each picked song can say why it was picked |
| Similar artists | A switch in Settings, off at first, for the whole house, lets similar songs use which artists the same people listen to. See [what is sent](docs/listenbrainz.md#similar-artists) |
| Playlist moodbars | Each row of the playlist shows its song's moodbar, which appears by itself once the server has built it |
| Home screen app | fig has an icon and a name of its own on the home screen of a phone or a tablet, and can open without the browser's bars. See [docs/home-screen.md](docs/home-screen.md) |
| Sleep timer | The music stops by itself after 15 to 60 minutes, once the song that plays has ended, or at the end of this song. On a phone, the button is under the playlist |
| Dead spots | On the road, the next song is kept in memory ahead of time, and music that stopped for want of a signal goes on by itself when it is back, for up to 10 minutes |
| Internet radio | A Radio tab with the stations of the house. Add one by the address of its stream, tap to play, and tap the song's name for the last 20. The player bar shows **Live** in place of the seek bar. On a phone, it opens from the Collection pane |
| Radio lab | A page at `/lab/radio` that tests what a device does with a live stream while locked, before internet radio is built. See [docs/radio-lab.md](docs/radio-lab.md) |
| Station directory | Search [Radio Browser](https://api.radio-browser.info) by name in the Radio tab, and add a station with one tap. See [what is sent](docs/radio.md) |
| Updates from Home Assistant | On a host with ha-deploy, a new release of the Docker images shows up in Home Assistant with an Install button. See [docs/ha-deploy.md](docs/ha-deploy.md) |
| Install button | Install fig as an app from its own settings, in Chrome or Edge over `https`. Elsewhere the settings say how. See [docs/home-screen.md](docs/home-screen.md) |
| Play next | In the menu of any song, album, or playlist: it plays right after the current song, before what is queued, and also while the playlist is shuffled |
