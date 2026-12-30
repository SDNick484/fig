#!/usr/bin/env bash
# Start the real server for the smoke test: a new data folder, a library of generated tones, a
# free port on 127.0.0.1, and no providers. The address is in uvicorn's "running on" line.
#
# With `radio` as its argument, radio is on against a made-up station, and still nothing leaves
# the machine: see scripts/fake_station.py.
#
# It stops, and removes what it made, on a signal or when its standard input closes. The second
# happens by itself when whoever started it is gone.
set -euo pipefail

cd "$(dirname "$0")/../.."
python=$PWD/.venv/bin/python
if [ ! -f web/dist/index.html ]; then
  echo "There is no web/dist. Run: make web-build" >&2
  exit 1
fi

folder=$(mktemp -d)
server=
stop() {
  trap '' INT TERM HUP
  if [ -n "$server" ]; then
    kill "$server" 2>/dev/null || true
    wait "$server" || true
  fi
  rm -rf "$folder"
}
trap stop EXIT
trap 'exit 1' INT TERM HUP

# Settings of the person who runs this do not count.
for name in "${!FIG_@}"; do unset "$name"; done

"$python" scripts/make_fixtures.py --smoke "$folder/music"

if [ "${1-}" = radio ]; then
  command=(scripts/fake_station.py)
else
  command=(-m uvicorn --factory fig.app:create_app_from_env --host 127.0.0.1 --port 0
    --no-access-log --timeout-graceful-shutdown 3)
fi

exec 3<&0
FIG_MUSIC_DIR=$folder/music FIG_DATA_DIR=$folder/data FIG_PROVIDERS_ENABLED=false \
  "$python" "${command[@]}" 3<&- &
server=$!
cat <&3 >/dev/null &
wait -n "$server" $!
