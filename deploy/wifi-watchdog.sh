#!/bin/bash
# Wi-Fi watchdog for the traffic-lights Pi. deploy/install.sh installs it as
# /usr/local/sbin/traffic-lights-wifi-watchdog and runs it with
# traffic-lights-wifi-watchdog.service.
#
# Why: on 2026-12-11 the building Wi-Fi (KMCS) dropped the Pi at 01:30. The reconnect
# failed during the WPA handshake. NetworkManager took that as a wrong password, asked
# for a new one (nobody can type it on a headless Pi) and gave up for good at 01:32.
# The Pi stayed offline (purple lights, no SSH) until it was power-cycled at 11:12.
#
# What: every minute, check for a default route. Once the Pi has been offline for
# 3 minutes, ask NetworkManager to connect the Wi-Fi again (every minute or two until
# it works). If it is still offline after 15 minutes, reboot, at most once an hour.
set -u

DEV="${WIFI_DEV:-wlan0}"
CHECK_EVERY="${CHECK_EVERY:-60}"                      # seconds between checks
RECONNECT_AFTER="${RECONNECT_AFTER:-180}"             # offline this long -> reconnect
REBOOT_AFTER="${REBOOT_AFTER:-900}"                   # offline this long -> reboot...
MIN_UPTIME_FOR_REBOOT="${MIN_UPTIME_FOR_REBOOT:-3600}" # ...but only if up for an hour

uptime_s() { cut -d. -f1 /proc/uptime; }   # monotonic: no clock jumps on a Pi without RTC
online()   { [ -n "$(ip -4 route show default 2>/dev/null)" ]; }

offline_since=""
while true; do
  now=$(uptime_s)
  if online; then
    if [ -n "$offline_since" ]; then
      echo "Network back after $(( now - offline_since ))s offline"
      offline_since=""
    fi
  else
    if [ -z "$offline_since" ]; then
      offline_since=$now
      echo "No network (no default route) - watching"
    fi
    gap=$(( now - offline_since ))
    if [ "$gap" -ge "$REBOOT_AFTER" ] && [ "$now" -ge "$MIN_UPTIME_FOR_REBOOT" ]; then
      echo "No network for ${gap}s - rebooting"
      systemctl reboot
      exit 0
    elif [ "$gap" -ge "$RECONNECT_AFTER" ]; then
      echo "No network for ${gap}s - asking NetworkManager to reconnect $DEV"
      nmcli --wait 45 device connect "$DEV" 2>&1 | head -n 3
    fi
  fi
  sleep "$CHECK_EVERY"
done
