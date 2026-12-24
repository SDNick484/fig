# Backup and restore

Run these in the `deploy` folder.

## What to keep

| What | Why |
|---|---|
| `/data/fig.db` | Profiles, statistics, ratings, playlists, and ListenBrainz accounts with their tokens. You cannot make them again |
| `/data/chosen-covers/` | The covers that listeners chose or uploaded, as they were sent. `fig.db` says which album each belongs to, so keep the two together |
| `fig.env` | Your settings |

The rest of `/data` can be rebuilt, so it needs no backup: `/data/covers`, which is
made again from the music and the chosen covers, moodbars, and transcodes. The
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

Then the chosen covers. A cover that is chosen or replaced between the two commands
can be missing from the backup, and its album then shows the automatic one.

```sh
covers="fig-chosen-covers-$(date +%Y-%m-%d).tar"
docker compose exec -T fig sh -c 'mkdir -p /data/chosen-covers && tar -cf - -C /data chosen-covers' > "$covers"
ls -l "$covers"
```

The database holds listening history, the email addresses of profiles, and the
[ListenBrainz](listenbrainz.md) token of each listener who connected an account, as plain
text. Whoever has a token can add listens to that account. Keep both files on another
machine, somewhere private.

## Restore

Set `backup` and `covers` to the files to restore. This stops fig, moves the present
database and chosen covers aside to `*.before-restore` (replacing those of an earlier
restore), and writes the backup as the user fig runs as. Without a file of chosen
covers, that line does nothing. Do not start fig between the two: it deletes chosen
covers that its database does not know.

```sh
backup=fig-YYYY-MM-DD.db
covers=fig-chosen-covers-YYYY-MM-DD.tar
test -s "$backup" && docker compose stop fig &&
docker compose run --rm -T fig sh -c 'cd /data && rm -f fig.db*.before-restore && for f in fig.db fig.db-wal fig.db-shm; do if [ -e "$f" ]; then mv "$f" "$f.before-restore"; fi; done && cat > fig.db' < "$backup"
test -s "$backup" && test -s "$covers" &&
docker compose run --rm -T fig sh -c 'cd /data && rm -rf chosen-covers.before-restore && if [ -e chosen-covers ]; then mv chosen-covers chosen-covers.before-restore; fi && tar -xf -' < "$covers"
docker compose up -d --wait
curl -s http://127.0.0.1:8080/api/health     # database ok
```

Then open fig and check that the profiles and playlists are there.

On a new machine, follow [install](install.md) first, with your saved `fig.env`,
and then restore.
