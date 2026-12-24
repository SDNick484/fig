#!/bin/sh
# CI: rehearse ha-deploy's release mode with fig and the real deployer, in a throwaway Alpine
# container of the deploy host's release.
#
#   docker run --rm -v "$PWD":/src:ro alpine:3.24 sh /src/deploy/rehearse.sh
#
# It tests the commit that is checked out, not uncommitted changes:
#   0. makes the host as docs/ha-deploy.md says, with data left by the Docker container, which
#      belongs to its user number, and a marker in the settings and in the data
#   1. adopts A, the commit under test: /api/health reports it, and the page is served
#   2. deploys B, a good change
#   3. deploys C, which cannot start, and sees the deployer put B back by itself
# Prints "ALL OK" last. It cannot show OpenRC as PID 1, the real network, or the real data.
set -eu

# The ha-deploy commit this was written against. Bump it with the contract.
HA_DEPLOY_REPO=https://github.com/SDNick484/ha-deploy
HA_DEPLOY_SHA=e4ee7b935dd78d09fb61784e0d349d336011e8bf

CONF=/etc/conf.d/fig
DATA=/var/lib/fig
URL=http://127.0.0.1:8080
CHECKOUT=/srv/apps/fig
ORIGIN=/srv/origin/fig.git
WORK=/srv/origin/work
STATE=/var/lib/ha-deploy-status/fig.json

step() { printf '\n==== %s\n' "$*"; }
ok() { printf 'ok: %s\n' "$*"; }
fail() {
	printf '\nFAIL: %s\n' "$*" >&2
	echo "::error title=Release rehearsal failed::$*"
	# shellcheck disable=SC2012  # the newest two by time; ha-deploy names them
	for f in $(ls -t /var/log/ha-deploy/fig/*.log 2>/dev/null | head -n 2) /var/log/fig.log "$STATE"; do
		[ -f "$f" ] && { printf '\n---- %s\n' "$f"; tail -n 60 "$f"; }
	done
	exit 1
}
as_deploy() { su -s /bin/sh deploy -c "cd / && $*"; }
git_deploy() { as_deploy "git -c user.name=Rehearsal -c user.email=rehearsal@example.com $*"; }
health_commit() {
	curl -s -m 5 $URL/api/health 2>/dev/null |
		python3 -c 'import json, sys; print(json.load(sys.stdin).get("commit") or "")' 2>/dev/null || true
}
reports() {   # reports COMMIT WHEN
	for _ in $(seq 100); do
		[ "$(health_commit)" = "$1" ] && return 0
		sleep 0.2
	done
	fail "$2, /api/health reports '$(health_commit)' and not $1"
}
state() { python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))[sys.argv[2]])' "$STATE" "$1"; }
kept() {
	grep -q '^# rehearsal marker$' $CONF || fail "$1 lost the marker in $CONF"
	[ "$(cat $DATA/marker)" = marker ] || fail "$1 lost the marker in $DATA"
	[ "$(cat $DATA/transcodes/marker)" = marker ] || fail "$1 lost what is left out of the copies"
	curl -s -H 'X-Requested-With: XMLHttpRequest' $URL/api/profiles | grep -q '"Alex"' || fail "$1 lost the profile"
}

step "What the host already has"
apk add --no-cache openrc git curl python3 nodejs npm >/dev/null
printf 'rc_sys="docker"\nrc_provide="loopback net"\n' >>/etc/rc.conf
mkdir -p /run/openrc && touch /run/openrc/softlevel
git config --global --add safe.directory '*'

step "ha-deploy"
git clone -q "$HA_DEPLOY_REPO" /tmp/ha-deploy
git -C /tmp/ha-deploy -c advice.detachedHead=false checkout -q "$HA_DEPLOY_SHA"
sh /tmp/ha-deploy/install.sh >/tmp/install.log 2>&1 || { cat /tmp/install.log; fail "ha-deploy's install.sh failed"; }
as_deploy "ha-deploy manifest-check /src/deploy/app.toml" || fail "deploy/app.toml is not valid"

step "The repo: A is the commit under test, B is a good change, C cannot start"
A=$(git -C /src rev-parse HEAD)
install -d -o deploy -g deploy /srv/origin /srv/apps
git clone -q --bare file:///src "$ORIGIN"
chown -R deploy:deploy "$ORIGIN"
git_deploy "clone -q $ORIGIN $WORK"
git_deploy "-C $WORK checkout -q -B main $A"
as_deploy "echo '# rehearsal: release B' >>$WORK/src/fig/app.py"
git_deploy "-C $WORK commit -q -am B"
B=$(as_deploy "git -C $WORK rev-parse HEAD")
as_deploy "echo 'raise RuntimeError(\"rehearsal: release C cannot start\")' >>$WORK/src/fig/app.py"
git_deploy "-C $WORK commit -q -am C"
C=$(as_deploy "git -C $WORK rev-parse HEAD")
git_deploy "-C $WORK push -q -f $ORIGIN $A:refs/heads/main"
git_deploy "clone -q -b main $ORIGIN $CHECKOUT"
echo "A=$A B=$B C=$C"

step "0. The host, as docs/ha-deploy.md says"
mkdir -p $DATA/transcodes /mnt/music
echo marker >$DATA/marker
echo marker >$DATA/transcodes/marker
chown -R 10001:10001 $DATA
addgroup -S fig
adduser -S -D -H -s /sbin/nologin -G fig fig
chown -R fig:fig $DATA
install -m 0600 /src/deploy/fig.confd $CONF
echo '# rehearsal marker' >>$CONF
cat >/etc/ha-deploy/projects.conf <<REG
fig name="fig" mode=release repo=SDNick484/fig src=$CHECKOUT dest=/opt/fig service=fig user=fig health=$URL/api/health checks="Release"
REG
/opt/ha-deploy/bin/ha-deploy-root sync-doas
as_deploy "ha-deploy manifest-check $CHECKOUT/deploy/app.toml --project fig" || fail "deploy/app.toml is outside the registry's pins"

step "1. Adopt A"
as_deploy "ha-deploy adopt fig --sha $A" || fail "adopt failed"
reports "$A" "after adopt"
[ "$(state result)" = adopted ] || fail "the result of adopt is $(state result)"
curl -s $URL/ | grep -q '<div id="app">' || fail "the page is not served"
curl -s $URL/api/health | grep -q '"library":"ok"' || fail "the library is not readable: $(curl -s $URL/api/health)"
pid=$(cat /run/supervise-fig.pid)
[ "$(stat -c %U "/proc/$(cat "/proc/$pid/task/$pid/children" | tr -d ' ')")" = fig ] || fail "fig does not run as the user fig"
curl -s -H 'X-Requested-With: XMLHttpRequest' -H 'Content-Type: application/json' \
	-d '{"name":"Alex","color":"#205ea6"}' $URL/api/profiles >/dev/null
kept adopt
du -sh /opt/fig/releases/* | sed 's/^/release: /'
ok "A runs from its release, and the data and settings are as they were"

step "2. Deploy B"
git_deploy "-C $WORK push -q $ORIGIN $B:refs/heads/main"
as_deploy "ha-deploy run fig deploy" >/dev/null || fail "the deploy of B failed"
reports "$B" "after the deploy of B"
kept "the deploy of B"
ok "B runs"

step "3. Deploy C, which cannot start"
git_deploy "-C $WORK push -q $ORIGIN $C:refs/heads/main"
if as_deploy "ha-deploy run fig deploy" >/dev/null; then fail "the deploy of C reported success"; fi
reports "$B" "after the rollback"
[ "$(state result)" = rolled_back ] || fail "the result of C is $(state result)"
kept "the rollback"
ok "B is back by itself"

rc-service fig stop >/dev/null || fail "fig does not stop"
printf '\nALL OK\n'
