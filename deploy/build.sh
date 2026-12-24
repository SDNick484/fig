#!/bin/sh
# Build one release for ha-deploy's release mode (deploy/app.toml names this as `build`).
#
# ha-deploy runs it as an unprivileged user, in a read-only export of the commit, with only
# PATH, HOME, HADEPLOY_OUT, and HADEPLOY_SHA set. What fig needs to run goes into
# $HADEPLOY_OUT, which becomes /opt/fig/releases/<sha>:
#   venv/   Python and the packages of requirements.lock, and fig itself
#   web/    the built frontend
# ha-deploy adds COMMIT, which /api/health reports, and the init script.
#
# A release runs from another path than the one it was built in, so the venv is made with
# --copies, and the init script starts `venv/bin/python -m uvicorn`, never venv/bin/uvicorn.
set -eu
: "${HADEPLOY_OUT:?run by ha-deploy, or set HADEPLOY_OUT to an empty directory}"

# The export is read-only, and both builds write beside their sources.
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
mkdir "$work/src"
cp -R README.md LICENSE pyproject.toml requirements.lock src web "$work/src/"
chmod -R u+w "$work/src"

cd "$work/src/web"
npm ci --no-audit --no-fund --loglevel=error --cache "$work/npm-cache"
npm run build
cp -R dist "$HADEPLOY_OUT/web"

cd "$work/src"
python3 -m venv --copies "$HADEPLOY_OUT/venv"
pip() { "$HADEPLOY_OUT/venv/bin/python" -m pip --disable-pip-version-check --no-input "$@"; }
# Wheels only: the host has no compiler.
pip install --quiet --no-cache-dir --only-binary=:all: -r requirements.lock
pip install --quiet --no-cache-dir --no-deps .
