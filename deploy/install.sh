#!/usr/bin/env bash
# Install Traffic Lights on a Raspberry Pi (Raspberry Pi OS Bookworm or newer).
# Run from the repo folder:   sudo ./deploy/install.sh
# Safe to re-run: updates the code, never overwrites your config or token.
set -euo pipefail

if [[ $EUID -ne 0 ]]; then echo "Run with sudo: sudo ./deploy/install.sh"; exit 1; fi
REPO="$(cd "$(dirname "$0")/.." && pwd)"

echo "==> Installing packages"
apt-get update -qq
apt-get install -y -qq python3 python3-requests python3-yaml python3-serial

echo "==> Creating service user"
id traffic-lights &>/dev/null || useradd --system --no-create-home --shell /usr/sbin/nologin traffic-lights
usermod -aG dialout,plugdev traffic-lights   # Pi OS Trixie gives FTDI dongles to plugdev

echo "==> USB-DMX access (udev rule for FTDI-based dongles such as the ENTTEC DMX USB Pro)"
cat > /etc/udev/rules.d/99-enttec-dmx.rules <<'EOF2'
# ENTTEC DMX USB Pro / FTDI FT232: let the traffic-lights service open it; also creates /dev/dmx
SUBSYSTEM=="tty", ATTRS{idVendor}=="0403", ATTRS{idProduct}=="6001", GROUP="traffic-lights", MODE="0660", SYMLINK+="dmx"
EOF2
udevadm control --reload-rules && udevadm trigger --subsystem-match=tty || true

echo "==> Keep logs across reboots (Pi OS keeps the journal in RAM only by default)"
mkdir -p /etc/systemd/journald.conf.d /var/log/journal
cat > /etc/systemd/journald.conf.d/50-traffic-lights-persistent.conf <<'EOF2'
# Written by traffic-lights install.sh: keep logs on the SD card so problems can be
# looked at after a reboot. Capped at 200 MB (the 32 GB card has plenty of room;
# 50 MB was flushed by a crash loop in under 5 hours on 2026-12-07).
[Journal]
Storage=persistent
SystemMaxUse=200M
EOF2
systemd-tmpfiles --create --prefix /var/log/journal || true
systemctl restart systemd-journald
journalctl --flush || true   # start writing to the SD card now, not at next boot

echo "==> Hardware watchdog (reboots the Pi by itself if it ever freezes)"
mkdir -p /etc/systemd/system.conf.d
if [[ -e /dev/watchdog || -e /dev/watchdog0 ]]; then
  cat > /etc/systemd/system.conf.d/50-traffic-lights-watchdog.conf <<'EOF2'
# Written by traffic-lights install.sh: systemd pats the Pi's hardware watchdog;
# if the system hangs for 15 s the watchdog resets the Pi.
[Manager]
RuntimeWatchdogSec=15s
RebootWatchdogSec=2min
EOF2
  systemctl daemon-reexec
else
  echo "    WARNING: no /dev/watchdog found; skipped (add dtparam=watchdog=on to /boot/firmware/config.txt and reboot)"
fi

echo "==> Wi-Fi watchdog (reconnects if NetworkManager gives up on the Wi-Fi; see deploy/wifi-watchdog.sh)"
install -m 755 "$REPO/deploy/wifi-watchdog.sh" /usr/local/sbin/traffic-lights-wifi-watchdog
cp "$REPO/deploy/traffic-lights-wifi-watchdog.service" /etc/systemd/system/
systemctl daemon-reload
systemctl enable traffic-lights-wifi-watchdog >/dev/null
systemctl restart traffic-lights-wifi-watchdog

echo "==> Copying code to /opt/traffic-lights"
mkdir -p /opt/traffic-lights
rm -rf /opt/traffic-lights/traffic_lights
cp -r "$REPO/traffic_lights" /opt/traffic-lights/
find /opt/traffic-lights -name __pycache__ -prune -exec rm -rf {} +
chmod -R a+rX /opt/traffic-lights   # service user must be able to read the code

echo "==> Config in /etc/traffic-lights"
mkdir -p /etc/traffic-lights
if [[ ! -f /etc/traffic-lights/config.yaml ]]; then
  cp "$REPO/config.example.yaml" /etc/traffic-lights/config.yaml
  echo "    created config.yaml (edit it)"
fi
if [[ ! -f /etc/traffic-lights/zendesk.env ]]; then
  printf 'ZENDESK_CLIENT_SECRET=paste-your-oauth-client-secret-here\n' > /etc/traffic-lights/zendesk.env
  echo "    created zendesk.env (paste your OAuth client secret in it)"
fi
chown root:root /etc/traffic-lights/zendesk.env
chmod 600 /etc/traffic-lights/zendesk.env
chmod 644 /etc/traffic-lights/config.yaml

echo "==> Helper command: traffic-lights"
cat > /usr/local/bin/traffic-lights <<'EOF'
#!/bin/sh
# Manual runs / tests. Use with sudo so the token file is readable, e.g.
#   sudo traffic-lights --check-zendesk     sudo traffic-lights --identify
set -a; [ -r /etc/traffic-lights/zendesk.env ] && . /etc/traffic-lights/zendesk.env; set +a
export PYTHONPATH=/opt/traffic-lights
exec python3 -m traffic_lights -c /etc/traffic-lights/config.yaml "$@"
EOF
chmod 755 /usr/local/bin/traffic-lights

echo "==> systemd service"
cp "$REPO/deploy/traffic-lights.service" /etc/systemd/system/traffic-lights.service
systemctl daemon-reload
# Not enabled here: without the secret the service can't start, and repeated failed starts
# reboot the Pi. The last setup step enables it; a service already enabled stays enabled.
if systemctl is-active --quiet traffic-lights; then systemctl restart traffic-lights; fi

cat <<'EOF'

Done. Next:
  1. sudo nano /etc/traffic-lights/zendesk.env     # paste the OAuth client secret
  2. sudo nano /etc/traffic-lights/config.yaml     # OAuth client_id, DMX port, tube addresses
  3. ls /dev/serial/by-id/                          # find the DMX dongle
  4. sudo traffic-lights --check-zendesk            # test the API
  5. sudo traffic-lights --identify                 # each tube lights white in turn (Ctrl+C to stop)
  6. sudo traffic-lights --demo                     # cycle through every state
  7. sudo systemctl enable --now traffic-lights && journalctl -u traffic-lights -f
EOF
