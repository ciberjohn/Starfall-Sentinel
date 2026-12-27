#!/usr/bin/env bash
# Exercises tools/self_update.sh against a local git remote, a fake GitHub API
# and a stub systemctl. Touches nothing outside a temporary directory.
set -uo pipefail
SRC="$(cd "$(dirname "$0")/.." && pwd)"
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
export GIT_CONFIG_GLOBAL="$T/gitconfig" STARFALL_API="file://$T/api"
export STARFALL_STATUS_URL="file://$T/status" STARFALL_SETTLE_S=0 STARFALL_POLL_S=0
git config --global user.name t; git config --global user.email t@example.invalid
git config --global init.defaultBranch main
mkdir -p "$T/bin" "$T/work/tools" "$T/api/repos/$T/origin/releases"
printf '#!/bin/sh\nexit 0\n' > "$T/bin/systemctl"; chmod +x "$T/bin/systemctl"
export PATH="$T/bin:$PATH"

git init -q --bare "$T/origin"
cd "$T/work" && git init -q && git remote add origin "$T/origin"
cp "$SRC/tools/self_update.sh" tools/
printf '.gitignore\nconfig.ini\ndata/\n' > .gitignore
# stand-in deploy.sh: "installs" by writing the status its version would give
printf '#!/bin/sh\ncat health > "%s/status"\necho deployed >> "%s/deploys"\n' "$T" "$T" > deploy.sh
chmod +x deploy.sh
commit() { echo "$1" > version; echo "$2" > health; git add -A; git commit -qm "$1"; }
GOOD='OK | live_age_s 0.5 | pings_today 1'
commit v1 "$GOOD"; git tag v1; git push -q origin main --tags
git clone -q "$T/origin" "$T/station"
echo 'precious' > "$T/station/config.ini"
release() { git push -q origin main --tags 2>/dev/null; echo "{\"tag_name\": \"$1\"}" > "$T/api/repos/$T/origin/releases/latest"; }
update() { : > "$T/deploys"; bash "$T/station/tools/self_update.sh" > "$T/log" 2>&1; }
fails=0
expect() { # name, wanted version, wanted number of deploy.sh runs
  local v n; v="$(cat "$T/station/version")"; n="$(wc -l < "$T/deploys")"
  if [ "$v" = "$2" ] && [ "$n" -eq "$3" ]; then echo "ok   $1"
  else echo "FAIL $1: on $v after $n deploys, wanted $2 after $3"; cat "$T/log"; fails=1; fi
}

update;                                       expect "no release published" v1 0
release v1; update;                           expect "already on the release" v1 0
commit v2 "$GOOD"; git push -q origin main; update; expect "merge without a release" v1 0
git tag v2; release v2; update;               expect "new release" v2 1
commit v3 'OFFLINE | live_age_s 99 | pings_today 0'; git tag v3; release v3
update;                                       expect "unhealthy release goes back" v2 2
update;                                       expect "failed release not retried" v2 0
commit v4 "$GOOD"; git tag v4; release v4
echo edit >> "$T/station/version"; update;    expect "local edits block it" "v2
edit" 0
git -C "$T/station" checkout -q -- version; update; expect "next release after a failure" v4 1
git checkout -q -b side; commit side "$GOOD"; git tag side; git checkout -q main
release side; update;                         expect "release not on main" v4 0
release v2; update;                           expect "older release never downgrades" v4 0
commit v5 "$GOOD"; printf '#!/bin/sh\nexit 1\n' > deploy.sh; git commit -qam v5; git tag v5; release v5
update;                                       expect "failing deploy.sh goes back" v4 1
[ "$(cat "$T/station/config.ini")" = precious ] || { echo "FAIL config.ini changed"; fails=1; }
[ "$fails" = 0 ] && echo "PASS: self-update test" || echo "FAIL: self-update test"
exit "$fails"
