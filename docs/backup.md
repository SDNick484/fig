# Backup and restore

Run these in the `deploy` folder.

## What to keep

| What | Why |
|---|---|
| `/data/fig.db` | Profiles, statistics, ratings, and playlists. The only thing in `/data` you cannot make again |
| `fig.env` | Your settings |

Covers, moodbars, and transcodes can be rebuilt, so they need no backup. The
music is yours to back up: fig only reads it. `fig.db.bak` is the copy fig makes
before a database change, not a backup of its own.

## Back up

Do not copy `fig.db` with `cp` while fig runs: recent changes are still in
`fig.db-wal`. The image has no `sqlite3` command, so use SQLite's online backup
through Python. fig can keep running.

```sh
docker compose exec -T fig python -c '
import os, sqlite3

data = os.environ["FIG_DATA_DIR"]
src = sqlite3.connect(f"file:{data}/fig.db?mode=rw", uri=True)
dst = sqlite3.connect(f"{data}/fig-backup.db")
src.backup(dst)
print(dst.execute("PRAGMA integrity_check").fetchone()[0])
dst.close()
src.close()
'
```

It prints `ok`. If it prints anything else, or an error, stop: you have no good
backup. Then copy the result out and remove the copy in the volume:

```sh
out="fig-$(date +%Y-%m-%d).db"
docker compose cp fig:/data/fig-backup.db "$out"
chmod 600 "$out"
docker compose exec -T fig rm /data/fig-backup.db
ls -l "$out"
```

The file holds listening history and the email addresses of profiles. Keep it on
another machine, somewhere private.

## Restore

Set `backup` to the file to restore. This stops fig, moves the present database
aside to `*.before-restore` (replacing those of an earlier restore), and writes
the backup as the user fig runs as.

```sh
backup=fig-YYYY-MM-DD.db
test -s "$backup" && docker compose stop fig &&
docker compose run --rm -T fig sh -c 'cd /data && rm -f fig.db*.before-restore && for f in fig.db fig.db-wal fig.db-shm; do if [ -e "$f" ]; then mv "$f" "$f.before-restore"; fi; done && cat > fig.db' < "$backup"
docker compose up -d --wait
curl -s http://127.0.0.1:8080/api/health     # database ok
```

Then open fig and check that the profiles and playlists are there.

On a new machine, follow [install](install.md) first, with your saved `fig.env`,
and then restore.
