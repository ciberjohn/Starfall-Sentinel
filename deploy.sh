#!/usr/bin/env bash
# Deploy the GRAVES meteor-scatter station on this machine: install rtl-sdr
# tools, verify the dongle, set up config.ini, and install/enable the
# graves-watch + graves-dashboard systemd user services for 24/7 operation.
# Safe to re-run (idempotent).
#
#   ./deploy.sh                 install or update from this checkout
#   ./deploy.sh --auto-update   also install new GitHub releases by itself from
#                               now on (tools/self_update.sh). To stop that:
#                               systemctl --user disable --now graves-update.timer
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SYSTEMD_USER_DIR="$HOME/.config/systemd/user"
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"  # unset over some SSH logins

AUTO_UPDATE=no
case "${1:-}" in
    "") ;;
    --auto-update) AUTO_UPDATE=yes ;;
    *) echo "usage: $0 [--auto-update]" >&2; exit 2 ;;
esac

echo "==> Repo directory: $REPO_DIR"

echo "==> Installing rtl-sdr tools"
if ! command -v rtl_test >/dev/null 2>&1; then
    sudo apt update
    sudo apt install -y rtl-sdr
else
    echo "    rtl-sdr already installed, skipping"
fi

echo "==> Checking for RTL-SDR dongle"
if lsusb | grep -qE "0bda:283[28]"; then
    echo "    RTL2832/2838 dongle present"
else
    echo "    WARNING: no RTL2832/2838 dongle detected on the USB bus"
fi

echo "==> Configuring config.ini"
if [ ! -f "$REPO_DIR/config.ini" ]; then
    cp "$REPO_DIR/config.ini.example" "$REPO_DIR/config.ini"
    echo "    Created config.ini from example — edit it to add your webhook URL"
else
    echo "    config.ini already exists, leaving it untouched"
fi

echo "==> Running hardware-free self-test"
python3 "$REPO_DIR/simulate.py" --test
python3 "$REPO_DIR/simulate.py" --test-iq

echo "==> Installing systemd user services"
mkdir -p "$SYSTEMD_USER_DIR"
for svc in graves-watch graves-dashboard graves-archive; do
    sed -e "s#/home/ciberjohn/graves-detector#$REPO_DIR#g" \
        "$REPO_DIR/$svc.service" > "$SYSTEMD_USER_DIR/$svc.service"
done
cp "$REPO_DIR/graves-archive.timer" "$SYSTEMD_USER_DIR/graves-archive.timer"

echo "==> Enabling linger so services run without an active login session"
ME="$(id -un)"
if [ "$(loginctl show-user "$ME" -p Linger --value 2>/dev/null)" != yes ]; then
    loginctl enable-linger "$ME"
fi

systemctl --user daemon-reload
systemctl --user enable graves-watch graves-dashboard
systemctl --user restart graves-watch graves-dashboard
systemctl --user enable --now graves-archive.timer

if [ -d "$HOME/Dropbox" ]; then
    echo "==> Dropbox found — installing daily backup timer"
    sed -e "s#/home/ciberjohn/graves-detector#$REPO_DIR#g" \
        "$REPO_DIR/graves-backup.service" > "$SYSTEMD_USER_DIR/graves-backup.service"
    cp "$REPO_DIR/graves-backup.timer" "$SYSTEMD_USER_DIR/graves-backup.timer"
    systemctl --user daemon-reload
    systemctl --user enable --now graves-backup.timer
else
    echo "==> No ~/Dropbox found — skipping backup timer (backup.sh needs a sync target)"
fi

# Opt-in, then kept: later runs refresh the units but never switch it on or off
if [ "$AUTO_UPDATE" = yes ] || systemctl --user is-enabled --quiet graves-update.timer 2>/dev/null; then
    echo "==> Automatic updates from GitHub releases: on"
    sed -e "s#/home/ciberjohn/graves-detector#$REPO_DIR#g" \
        "$REPO_DIR/graves-update.service" > "$SYSTEMD_USER_DIR/graves-update.service"
    cp "$REPO_DIR/graves-update.timer" "$SYSTEMD_USER_DIR/graves-update.timer"
    systemctl --user daemon-reload
    systemctl --user enable --now graves-update.timer
else
    echo "==> Automatic updates: off (turn on with ./deploy.sh --auto-update)"
fi

echo "==> Done. Status:"
systemctl --user --no-pager status graves-watch graves-dashboard || true

echo
echo "Dashboard: http://localhost:8090"
echo "Health:    curl http://localhost:8090/status"
