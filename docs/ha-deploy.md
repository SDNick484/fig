# Run fig with ha-deploy

[ha-deploy](https://github.com/SDNick484/ha-deploy) installs apps on one Alpine
host as OpenRC services, without Docker. It deploys every green merge to `main` by
itself, and puts the last release back when a new one does not start. This page is
for a host where it already runs. For anything else, use
[Docker](install.md).

What differs from Docker:

- fig follows `main`, and not the release tags.
- fig restarts at each deploy. A song that plays goes on after a few seconds: the
  browser asks again by itself.
- There is no container around fig. It runs as its own user, `fig`, which can write
  only to its data and its log.
- The [MCP service](mcp.md) is not part of it.

| Path | What it is |
|---|---|
| `/etc/conf.d/fig` | Your settings. ha-deploy never touches them |
| `/var/lib/fig` | The database, the covers, and the transcodes |
| `/opt/fig/current` | The release that runs, a link into `/opt/fig/releases/` |
| `/var/log/fig.log` | The log |
| `/var/backups/ha-deploy/fig/` | Copies of the database and the chosen covers from before each of the last deploys |

Those copies are for a failed deploy. They are not a backup.

## Back up

[Backup and restore](backup.md) says what to keep and why. Its commands are for Docker.
Here, as root, while fig runs:

```sh
umask 077
out="fig-$(date +%Y-%m-%d)"
/opt/fig/current/venv/bin/python - "$out.db" <<'PY'
import sqlite3, sys

src = sqlite3.connect("file:/var/lib/fig/fig.db?mode=ro", uri=True)
dst = sqlite3.connect(sys.argv[1])
src.backup(dst)
print(dst.execute("PRAGMA integrity_check").fetchone()[0])
PY
[ ! -d /var/lib/fig/chosen-covers ] || tar -cf "$out-chosen-covers.tar" -C /var/lib/fig chosen-covers
cp /etc/conf.d/fig "$out.confd"
```

It prints `ok`. If it prints anything else, or an error, you have no good backup. Keep
the files on another machine.

## First deploy

As root on the host. It must have `git`, `nodejs`, and `npm`: the first build needs
them.

### 1. Stop the container, if fig runs in Docker

Make a [backup](backup.md#back-up) first. Then, in fig's `deploy` folder:

```sh
docker compose down
```

This keeps the data. The next steps expect it in `/var/lib/fig`. If yours is in the
Docker volume, copy it there first:

```sh
mkdir -p /var/lib/fig
docker run --rm -v fig-data:/from:ro -v /var/lib/fig:/to alpine cp -a /from/. /to/
```

### 2. The user, the data, and the settings

The container's user had the number 10001. The service has a user of its own:

```sh
addgroup -S fig
adduser -S -D -H -s /sbin/nologin -G fig fig
mkdir -p /var/lib/fig
chown -R fig:fig /var/lib/fig
su -s /bin/sh fig -c 'ls /mnt/music | head -n 3'      # it must be able to read the music
```

```sh
install -d -o deploy -g deploy /srv/apps
su -s /bin/sh deploy -c 'git clone https://github.com/SDNick484/fig.git /srv/apps/fig'
install -m 0600 /srv/apps/fig/deploy/fig.confd /etc/conf.d/fig
vim /etc/conf.d/fig
```

From `fig.env`, take over `FIG_ALLOWED_HOSTS`, `FIG_BIND_ADDRESS`, and the two
`FIG_ACCESS_` settings. `FIG_HOST_MUSIC` is `FIG_MUSIC_DIR` here. Keep `127.0.0.1` in
`FIG_ALLOWED_HOSTS`, and use it or `0.0.0.0` as the bind address: ha-deploy asks for
fig's health there.

### 3. Register and adopt

Add this line to `/etc/ha-deploy/projects.conf`:

```
fig name="fig" mode=release repo=SDNick484/fig src=/srv/apps/fig dest=/opt/fig service=fig user=fig health=http://127.0.0.1:8080/api/health checks="Release"
```

```sh
rc-service ha-deploy reload
su -s /bin/sh deploy -c 'ha-deploy manifest-check /srv/apps/fig/deploy/app.toml --project fig'
su -s /bin/sh deploy -c 'ha-deploy adopt fig --sha "$(git -C /srv/apps/fig rev-parse HEAD)"'
rc-update add fig default
curl -s http://127.0.0.1:8080/api/health              # database ok, library ok, and the commit
```

From here on, merges deploy by themselves. To stop that for a while:
`su -s /bin/sh deploy -c 'ha-deploy hold fig'`, and `release` in place of `hold` to go
on.

### If it does not work

`adopt` undoes nothing, and says at which step it stopped. `/var/log/fig.log` has
fig's own words. To go back to Docker:

```sh
rc-service fig stop
chown -R 10001:10001 /var/lib/fig
docker compose up -d --wait                           # in fig's deploy folder
```

## Changing the deploy files

The CI job **Release** runs `deploy/rehearse.sh`: a real adopt, deploy, and rollback
with a pinned ha-deploy in an Alpine container. To run it here, on what is committed:

```sh
docker run --rm -v "$PWD":/src:ro alpine:3.24 sh /src/deploy/rehearse.sh
```

It needs a plain clone, and not a git worktree.
