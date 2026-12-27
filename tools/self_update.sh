#!/usr/bin/env bash
# Update this station to the newest GitHub release. Run every 10 minutes by
# graves-update.timer; install that with: ./deploy.sh --auto-update
#
# Publishing a release on GitHub is what deploys. The station asks GitHub, so
# nothing can connect in and no key is stored anywhere. Only a full release
# whose commit is on main is taken. If the new version is not healthy the old
# one is put back, and that release is not tried again.
#
# config.ini and data/ are never touched. Log: journalctl --user -u graves-update
set -uo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
STATUS_URL="${STARFALL_STATUS_URL:-http://localhost:8090/status}"
API="${STARFALL_API:-https://api.github.com}"
SETTLE_S="${STARFALL_SETTLE_S:-40}"   # longer than /status takes to notice a dead detector
FAILED="$REPO/.git/starfall-update-failed"

say() { echo "[self-update] $*"; }

notify() {
  say "$1"
  local url
  url="$(sed -n 's/^webhook[[:space:]]*=[[:space:]]*//p' "$REPO/config.ini" 2>/dev/null | head -1 | tr -d ' \r')"
  [ -n "$url" ] || return 0
  curl -s -m 10 -o /dev/null -H 'Content-Type: application/json' \
    -d "{\"content\": \"$1\"}" "$url" || say "webhook post failed"
}

# Healthy = both services up and samples arriving, three checks in a row.
healthy() {
  local good=0 text age
  sleep "$SETTLE_S"
  for _ in $(seq 1 16); do
    text="$(curl -s -m 4 "$STATUS_URL")"
    age="$(sed -n 's/.*live_age_s \([0-9]*\).*/\1/p' <<<"$text")"
    if systemctl --user is-active --quiet graves-watch graves-dashboard \
        && [[ "$text" == OK* ]] && [ "${age:-999}" -lt 30 ]; then
      good=$((good + 1))
      [ "$good" -ge 3 ] && return 0
    else
      good=0
    fi
    sleep "${STARFALL_POLL_S:-5}"
  done
  return 1
}

install_commit() {
  git checkout -q --detach "$1" && ./deploy.sh </dev/null && healthy
}

# Everything lives in functions, so bash has read the whole file before the
# checkout replaces it.
main() {
  cd "$REPO" || exit 1
  exec 9>"$REPO/.git/starfall-update.lock"
  flock -n 9 || { say "another update is running"; exit 0; }

  local slug tag new old
  slug="$(git remote get-url origin | sed -E 's#^.*github\.com[:/]##; s#\.git$##; s#/$##')"
  tag="$(curl -sf -m 20 "$API/repos/$slug/releases/latest" \
    | python3 -c 'import json,sys; print(json.load(sys.stdin)["tag_name"])' 2>/dev/null)"
  if [[ ! "$tag" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]]; then
    say "no release to install (none published, or GitHub unreachable)"
    exit 0
  fi

  git fetch -q origin "+refs/heads/main:refs/remotes/origin/main" \
    "+refs/tags/$tag:refs/tags/$tag" || { say "fetch failed"; exit 1; }
  new="$(git rev-parse "refs/tags/$tag^{commit}")" || exit 1
  old="$(git rev-parse HEAD)"

  # already installed, or this checkout is ahead of the release
  git merge-base --is-ancestor "$new" "$old" && exit 0
  [ "$(cat "$FAILED" 2>/dev/null)" = "$new" ] && exit 0
  if ! git merge-base --is-ancestor "$new" origin/main; then
    say "$tag is not on main, ignoring it"
    exit 1
  fi
  if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
    say "local changes in tracked files, not updating to $tag:"
    git status --short --untracked-files=no
    exit 1
  fi

  say "updating ${old:0:7} -> $tag (${new:0:7})"
  if install_commit "$new"; then
    rm -f "$FAILED"
    notify "Station updated to $tag (${new:0:7}), healthy"
    exit 0
  fi
  echo "$new" > "$FAILED"
  say "$tag failed, going back to ${old:0:7}"
  if install_commit "$old"; then
    notify "Update to $tag FAILED, station is back on ${old:0:7} and healthy"
  else
    notify "Update to $tag FAILED and going back to ${old:0:7} did not recover the station. It needs attention."
  fi
  exit 1
}

main "$@"
