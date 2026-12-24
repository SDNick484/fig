# fig-mcp

fig's MCP service. Someone connects Claude to it, signs in with Cloudflare Access, and
can then ask about their own library, plays, and playlists. It is a separate process that
reads fig over HTTP, so none of its packages are in fig itself. It has no database, no
music, and no state.

## Tools

| Tool | Does |
|---|---|
| `search_library` | Finds songs by the filter bar's text, or by a smart playlist's rules |
| `get_track` | One song with its statistics |
| `get_listening` | What was played in a period: plays, or counts by song, artist, or album |
| `list_playlists`, `get_playlist` | Saved and smart playlists |
| `create_playlist` | Saves a new playlist of 1 to 500 songs. Only with `FIG_MCP_WRITES=playlists` |

Nothing plays, changes, renames, or deletes. An answer holds at most 100 songs, plays, or
playlists, and says how many there are.

## Whose data

- Access adds a signed token to each request, and the service checks it. The email in it
  goes to fig, together with a secret that both share, and fig names the profile that has
  that email. This happens for each call, and nothing is kept.
- With an email that no profile has, or with a service token, every tool answers with how
  to set it up, and with no data.
- No tool has an argument that names a profile.
- There is no way to run it without sign-in.

## Running it

`mcp/Dockerfile` makes the image `fig-mcp`, which the compose file in `deploy/` runs when
its profile `mcp` is on. [docs/mcp.md](../docs/mcp.md) is the guide.

## Settings

Environment variables. The first four are required, and the service does not start
without them.

| Variable | Default | Meaning |
|---|---|---|
| `CF_ACCESS_TEAM_DOMAIN` | | Access team domain, such as `<team>.cloudflareaccess.com` |
| `CF_ACCESS_AUD` | | Audience (AUD) tag of this service's own Access application, not of fig's |
| `FIG_MCP_SECRET` | | The same value as in fig's settings, 32 characters or more. `openssl rand -hex 32` makes one |
| `FIG_URL` | | fig's address on the private network, such as `http://fig:8080`. fig's `FIG_ALLOWED_HOSTS` must include its host name |
| `FIG_MCP_WRITES` | nothing | `playlists` adds `create_playlist`. Anything else means reading only |
| `MCP_PUBLIC_HOSTS` | | The host name that the tunnel serves, such as `mcp.example.com` |
| `MCP_HTTP_BIND` | `127.0.0.1` | Address to listen on. In a container, `0.0.0.0` |
| `MCP_HTTP_PORT` | `8081` | Port |
| `MCP_HTTP_PATH` | `/mcp` | Path of the endpoint |
| `MCP_ALLOWED_EMAILS` | everyone whom Access lets in | Emails to accept, separated by commas |

`python -m fig_mcp.http` runs it. `/healthz` answers without a sign-in, and says only
whether fig is healthy.

## Development

From the top of the repository:

```sh
make setup-mcp      # mcp/.venv, with the packages in mcp/requirements.lock
make -j check-mcp   # ruff, mypy, pytest, and the check of the shared files
make lock           # after a change to the dependencies
```

`make check` does not include these, and CI runs them in a job of its own. The version in
`src/fig_mcp/__init__.py` is always fig's.

### Shared files

`remote.py` (the Access check), `logsafe.py`, `tools.py`, their tests, and
`scripts/sync_shared.py` are copies from
[mcp-server-shared](https://github.com/SDNick484/mcp-server-shared) (MIT license), at the
commit that `shared.lock` names. Never edit them here. Change them there, and then run:

```sh
cd mcp && .venv/bin/python scripts/sync_shared.py --update
```

If `shared.lock` takes in another module, list its files in `scripts/check_private.py`
too, because the shared tests hold made-up private addresses.
