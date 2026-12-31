# Run fig with ha-deploy

[ha-deploy](https://github.com/SDNick484/ha-deploy) keeps the apps on one Alpine
host up to date, and puts the last version back when a new one does not start. This
page is for a host where it already runs. For anything else, use
[Docker](install.md) by itself.

There are two ways. Use one of them:

| | [With Docker](#with-docker) | [Without Docker](#without-docker) |
|---|---|---|
| What runs | The published images | An OpenRC service, built on the host |
| What is new | Each release | Each green merge to `main` |
| When it is installed | When you say so, or by itself if you choose that | By itself |
| [MCP service](mcp.md) | Included, if it is on | Not included |

## With Docker

ha-deploy watches the image tag `latest`, which moves only when fig has a new release. It
needs a ha-deploy that knows `mode=compose` (its `main` does since 2026-12-30).

Make fig run with Docker as in [install](install.md) first. ha-deploy then wants the compose
file in a shape that differs from that guide in three ways:

- The images are `latest`. With a version in the file, it would never see a newer one.
- `.env` is a file, and not a link. ha-deploy refuses a link.
- There is no `compose.override.yaml`. ha-deploy does not upgrade a container that was made
  with one.

### 1. A folder for the compose file

As root, with a [backup](backup.md) made. Set `from` to the `deploy` folder that fig runs from
now:

```sh
from=/root/fig/deploy
install -d -m 0755 /srv/fig
install -m 0644 "$from/compose.yaml" /srv/fig/compose.yaml
install -m 0600 "$from/fig.env" /srv/fig/.env
cd /srv/fig
ln -s .env fig.env               # the compose file asks for this name
sed -i -E -e '/# A release, never latest/d' \
  -e 's#(image: ghcr.io/sdnick484/fig(-mcp)?):.*#\1:latest#' compose.yaml
```

Only if you had a `compose.override.yaml` for the
[memory limits](install.md#3-unprivileged-lxc-containers), take the limits out of the file itself:

```sh
sed -i '/mem_limit:/d' compose.yaml
```

Then make the container again from the new file. The data stays: it is in the same volume or
folder as before.

```sh
docker compose config --images                         # latest, for each
docker compose pull
docker compose up -d --wait --force-recreate
curl -s http://127.0.0.1:8080/api/health               # database ok, library ok
```

ha-deploy asks for fig's health at `127.0.0.1`. So keep that in `FIG_ALLOWED_HOSTS`, and use it
or `0.0.0.0` as `FIG_BIND_ADDRESS`.

### 2. Register

`/srv/fig`, `compose.yaml`, and `.env` must belong to root, and nobody else may be able to
write them. Add this line to `/etc/ha-deploy/projects.conf`:

```
fig name="fig" mode=compose compose=/srv/fig/compose.yaml health=http://127.0.0.1:8080/api/health
```

```sh
rc-service ha-deploy reload
su -s /bin/sh deploy -c 'ha-deploy status fig'         # it also says if an upgrade would be refused
```

### Updating

Use the Install button in Home Assistant, or:

```sh
su -s /bin/sh deploy -c 'ha-deploy run fig upgrade'
```

With `auto=yes` at the end of the line in `projects.conf`, ha-deploy installs a new release by
itself, an hour or two after it is published. Read what its README says about trust first.

- **Make a [backup](backup.md) before an update.** ha-deploy makes none. When a new version is not healthy,
  it puts the old image back, but not the database. fig's own copy from before a database
  change is `/data/fig.db.bak`.
- The compose file is yours now, and no update changes it. When the
  [changelog](../CHANGELOG.md) names a change to `deploy/compose.yaml`, make it by hand.
- The commands in the other guides that say to run them in the `deploy` folder work in `/srv/fig`.

## Without Docker

fig runs as an OpenRC service. ha-deploy deploys every green merge to `main` by itself.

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

### Back up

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

### First deploy

As root on the host. It must have `git`, `nodejs`, and `npm`: the first build needs
them.

#### 1. Stop the container, if fig runs in Docker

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

#### 2. The user, the data, and the settings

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

#### 3. Register and adopt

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

#### If it does not work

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
