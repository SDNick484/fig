#!/bin/sh
# Checks that the files mcp/shared.lock covers are still those of the pinned commit.
# Usage: check_shared.sh PYTHON, run in mcp/.
#
# sync_shared.py reads the files from raw.githubusercontent.com. It exits with 1 when one differs,
# and with 2 when it could not tell, as when that server is too busy to answer. Then git gets the
# same commit from github.com, and the files are compared with that copy. The commit is asked for
# by its hash, and git refuses any other content, so this check is no weaker.
set -eu

python=$1
field() { sed -n "s/^$1 = \"\([^\"]*\)\"\$/\1/p" shared.lock; }

copy=$(mktemp -d)
trap 'rm -rf "$copy"' EXIT

from_git() {
  git -C "$copy" init -q &&
    git -C "$copy" fetch -q --depth 1 "https://github.com/$(field repo).git" "$(field commit)" &&
    git -C "$copy" -c advice.detachedHead=false checkout -q FETCH_HEAD &&
    [ "$(git -C "$copy" rev-parse HEAD)" = "$(field commit)" ]
}

for wait in 5 15 30 0; do
  status=0
  "$python" scripts/sync_shared.py --check || status=$?
  [ "$status" -eq 2 ] || exit "$status"
  echo "Not checked. Getting the pinned commit with git."
  if from_git; then
    status=0
    "$python" scripts/sync_shared.py --check --source "$copy" || status=$?
    exit "$status"
  fi
  [ "$wait" -eq 0 ] || { echo "Not checked. Trying again in $wait seconds."; sleep "$wait"; }
done
exit 2
