# Traffic Lights

The Manila hub's amaran PT4c pixel tubes show the Zendesk Talk queue:

These rules match the NL traffic-light system:

| Light | State | Meaning | Trigger |
|---|---|---|---|
| Steady green | `idle` | Everything under control | Nobody waiting |
| Yellow raindrops | `waiting` | Someone is waiting (attention needed soon) | 1 caller waiting, up to 30 s |
| Red raindrops | `queue` | Queue is building, please jump in if you can | 2 or more waiting, **or** longest wait over 30 s |
| Flashing red | `critical` | Critical, should never happen | Longest wait over 90 s, **or** no agents online |

Manila also has two extra states:

| Light | State | Trigger |
|---|---|---|
| Off | `closed` | Outside 04:00–16:00 Manila time and nobody waiting |
| Purple blink every 3 s | `error` | No good answer from Zendesk for 30 s, so the lights can't be trusted |

When more than one state applies, the more urgent one wins. The order is: error, critical, queue, waiting, closed, idle. A waiting caller always lights the tubes, even when the hub is closed. "No agents online" only counts as critical during opening hours, or whenever a caller is waiting. You can change every threshold, colour and effect in `config.yaml`.

```
Zendesk Talk API ──HTTPS every 2 s──▶ Raspberry Pi ──USB──▶ USB-DMX dongle ──DMX──▶ amaran adapter ─▶ Tube 1
                                                                                 └─▶ amaran adapter ─▶ Tube 2 ─▶ …
```

---

## 1. Hardware

What the Manila setup has (Nov 2026):

| Item | Qty | Status |
|---|---|---|
| amaran PT4c pixel tube | 2 | ✅ |
| amaran Type-C to DMX Adapter (with USB-C input) | 2 | ✅ one per tube |
| CanaKit Raspberry Pi 4 (2 GB) starter kit | 1 | ✅ more than enough |
| 5-pin DMX cable, 10 ft | 2 | ✅ Pi→Tube 1, Tube 1→Tube 2 |
| 5-pin DMX terminator, 120 Ω | 2 | ✅ one used, one spare |
| ENTTEC DMX USB Pro (70304), with USB cable | 1 | ✅ `driver: enttec_pro` |
| USB-C power supply per tube (into the adapter's USB-C input) | 2 | ❓ needed for 24/7 running |

### Alternatives to the ENTTEC (for reference)

| Option | `dmx.driver` | Notes |
|---|---|---|
| **A. Enttec DMX USB Pro** or **DMXking ultraDMX Micro** (recommended) | `enttec_pro` | Plug and play. Has its own microcontroller, so timing is rock-solid. Get the **5-pin** version, or add a 3→5-pin adapter. |
| B. Cheap "USB to DMX" FTDI cable (Enttec Open DMX clone) | `open_dmx` | Widely sold on Lazada/Shopee. Usually fine for 2 tubes, but can flicker now and then. |
| C. DIY: RS485 module on the Pi's GPIO | `uart` | Cheapest option (a MAX485/MAX3485 module plus a 5-pin female XLR socket), but needs wiring. See [DIY DMX output](#diy-dmx-output-option-c) below. |

> Bluetooth / Sidus Link can't be used here: it has no open API. Wired DMX is the supported way to control the tubes from a computer.

## 2. Wire it up

1. Pi USB port → USB-DMX dongle.
2. Dongle DMX out → (DMX cable 1) → **In** on Tube 1's amaran adapter.
3. Adapter's USB-C cable → tube's USB-C port. USB-C power supply → adapter's USB-C **input**.
4. Tube 1 adapter **Out** → (DMX cable 2) → Tube 2 adapter **In**.
5. Terminator into Tube 2 adapter's **Out**.

## 3. Set up each tube

On the tube: **MENU → DMX Settings**.

| Setting | Value |
|---|---|
| Profile | **HSI, 16 pixels** (spec "Mode 14", 48 channels). This matches `mode: hsi16`. |
| Address | Tube 1 = **1**, Tube 2 = **49**, Tube 3 = **97**, Tube 4 = **145**… (each tube uses 48 channels; up to 10 tubes fit in one universe) |
| DMX loss behaviour | **Fade to Black** or **Black Out**. If the Pi dies, the tubes then go dark instead of staying stuck on green, which would look like "all clear". |

- Hold **OK for 2 s** to lock the address.
- **Leave the tube on the DMX Settings screen.** The tube only listens to DMX while that screen is open.
- If 16-pixel profiles don't appear in the menu, update the tube firmware with the Sidus Link app. As a fallback, use a whole-tube profile: `mode: rgb` (7 ch) or `mode: cct_rgb` (10 ch). These have no raindrops, just colour changes.
- For 24/7 use, look at the tube's **Power Mode** setting ("No battery" runs from the adapter with the battery removed). This stops the battery sitting on charge permanently.

## 4. Zendesk access (OAuth)

Zendesk stopped issuing API tokens on 27 Oct 2026 and switches off all remaining tokens on 30 Apr 2027, so the Pi uses an **OAuth client** instead.

1. As an admin, go to **Zendesk Admin Center → Apps and integrations → APIs → OAuth clients → Add OAuth client**.
   - Name: `Manila Traffic Lights`
   - Identifier: `manila-traffic-lights`. This must match `zendesk.client_id` in `config.yaml`.
   - Client kind: **Confidential**
   - Redirect URLs: leave empty, if allowed. Otherwise use `https://localhost`, which is never used.
   - Scopes: **read** only, if the form offers a choice
2. **Save**, then copy the **Secret** straight away. Zendesk only shows it once; if you lose it, you can regenerate it.
3. The Pi swaps the identifier and secret for a short-lived access token (1 hour) and renews it automatically.
4. The lights' calls act as the admin who created the client, but with read-only access. If you'd rather not tie it to a person, create the client from a dedicated admin account.
5. The Pi calls `GET /api/v2/channels/voice/stats/current_queue_activity`. Zendesk allows 2,500 calls per 5 minutes on that endpoint, and polling every 2 s uses about 6% of it.

> This needs native **Zendesk Talk**. If calls run through a partner phone system (Aircall, Talkdesk, etc.), this endpoint won't see them.

## 5. Prepare the Raspberry Pi

1. The CanaKit microSD card comes preloaded with NOOBS, which is outdated, so don't use it. Put the card in the kit's USB card reader (a MacBook Air needs a USB-C to USB-A adapter for the reader) and use **Raspberry Pi Imager** to flash **Raspberry Pi OS Lite (64-bit)**. This is Debian 13 "Trixie", and flashing erases the card. In the Imager settings:
   - hostname `traffic-lights`
   - enable SSH
   - set user and password
   - Wi-Fi if needed
   - time zone **Asia/Manila**
2. Boot the Pi, then from your Mac:

   ```bash
   scp -r ~/Repos/traffic-lights <user>@traffic-lights.local:~
   ssh <user>@traffic-lights.local
   sudo apt update && sudo apt full-upgrade -y
   cd ~/traffic-lights
   sudo ./deploy/install.sh
   ```

3. Add the OAuth secret and settings:

   ```bash
   sudo nano /etc/traffic-lights/zendesk.env      # ZENDESK_CLIENT_SECRET=...
   sudo nano /etc/traffic-lights/config.yaml      # client_id, subdomain, DMX driver/port, tubes
   ```

4. Find the dongle. Use the `/dev/serial/by-id/...` path as `dmx.port`, because it doesn't change between reboots:

   ```bash
   ls -l /dev/serial/by-id/
   ```

## 6. Test, then go live

```bash
sudo traffic-lights --check-zendesk   # prints the live queue numbers + which state the lights would show
sudo traffic-lights --identify        # lights each tube white in turn -> confirms addresses (Ctrl+C)
sudo traffic-lights --look waiting    # hold one state: idle, waiting, queue, critical, closed, error
sudo traffic-lights --demo            # cycle through all states every 6 s

sudo systemctl enable --now traffic-lights   # run for real, now and after every boot
journalctl -u traffic-lights -f       # watch state changes
```

Stop the service before manual tests (`sudo systemctl stop traffic-lights`), because only one program can use the DMX dongle at a time.

### Try it on your Mac first (no hardware)

```bash
cd ~/Repos/traffic-lights
pip3 install -r requirements.txt
python3 -m traffic_lights -c config.example.yaml --demo --simulate
```

The tubes are drawn as coloured blocks in the terminal.

## 7. Updating

Copy the new folder to the Pi again (or `git pull`), then run `sudo ./deploy/install.sh`. Your config and secret are kept.


## DIY DMX output (option C)

The Pi 4's main UART can send DMX through a 5 V RS485 module (MAX485) or a 3.3 V one (MAX3485). Only the Pi's TX pin is used, so nothing can feed 5 V back into the Pi.

| Pi 4 pin | RS485 module | 5-pin XLR **female** socket |
|---|---|---|
| Pin 2 (5V) | VCC, **DE** and **RE** tied together (always transmit) | |
| Pin 6 (GND) | GND | Pin 1 (common) |
| Pin 8 (GPIO 14 / TXD) | DI | |
| | A | Pin 3 (Data +) |
| | B | Pin 2 (Data −) |

To free up the UART:
1. Add to `/boot/firmware/config.txt`:
   ```
   enable_uart=1
   dtoverlay=disable-bt
   ```
2. Run `sudo raspi-config` → Interface Options → Serial Port: login shell **No**, hardware **Yes**.
3. Reboot.
4. In `config.yaml`, set `driver: uart` and `port: /dev/ttyAMA0`.

## Troubleshooting

| Symptom | Check |
|---|---|
| Purple blink | Zendesk is unreachable or rejecting the credentials. Run `sudo traffic-lights --check-zendesk`, which says whether the problem is the network, the client id or secret, or permissions. If it lasts 5 minutes, the service restarts itself (`restart_after_seconds`), so a stuck connection clears on its own; purple that keeps coming back means a real network or credentials problem. Logs survive reboots: `journalctl -u traffic-lights -b -1` shows the previous boot. |
| Purple blink and no SSH or ping | The Pi lost the Wi-Fi. The Pi itself is fine (it is still animating the lights). NetworkManager sometimes gives up after a failed reconnect, because it decides the Wi-Fi password is wrong (11 Dec 2026). The Wi-Fi watchdog (`traffic-lights-wifi-watchdog`) asks it to reconnect after 3 minutes offline and reboots the Pi after 15 minutes (at most once an hour), so this should clear on its own. Afterwards: `journalctl -b -1 -u traffic-lights-wifi-watchdog -u NetworkManager`. |
| Lights off during opening hours, Pi still reachable | The DMX dongle dropped off USB (`journalctl -u traffic-lights` shows `could not open port /dev/ttyUSB0`). The service now reboots the Pi after about 6 minutes of failed starts, which resets USB. If the lights stay off after that, check the ENTTEC's USB cable. To stop the reboot loop while you work on the hardware: `sudo systemctl disable --now traffic-lights` (re-enable with `sudo systemctl enable --now traffic-lights`). |
| Pi frozen (no ping, no SSH) | The hardware watchdog resets it within about 15 seconds. If it still happens, check `journalctl -b -1 -k` for undervoltage or SD card (`mmc`) errors. |
| Nothing lights | The tube isn't on its DMX Settings screen; the address or profile doesn't match `config.yaml`; the terminator is missing; or `dmx.port` is wrong. Try `--identify`. |
| Colours are right but all pixels move together | The tube is on a whole-tube profile. Set the 16-pixel HSI profile. |
| Rain falls the wrong way | Add `reverse: true` to that tube in `config.yaml`. |
| `Permission denied: /dev/ttyUSB0` | Run manual tests with `sudo`. The service user is already in `dialout`. |
| Open DMX cable flickers | Normal for those cables on Linux. An Enttec Pro-style dongle fixes it. |

## Project layout

```
traffic_lights/
  zendesk.py    polls the Talk queue API in a background thread
  states.py     queue numbers + opening hours -> state name
  effects.py    solid, pulse, blink, rain, chase
  fixtures.py   amaran PT channel layouts (hsi16, rgb16, rgb, ...)
  dmx.py        Enttec Pro, Open DMX, Art-Net, terminal simulator
  app.py        main loop + CLI
deploy/         install.sh, systemd units, Wi-Fi watchdog
tests/          python3 -m pytest
```

References:
- [amaran PT DMX Profile Specification V1.0](https://amarancreators.com/cdn/shop/files/amaran-PT-DMX-Profile-Specification-V1.0.pdf)
- [amaran PT manual](https://amarancreators.com/cdn/shop/files/amaran-PT-Product-Manual-V1.2-0207.pdf)
- [Zendesk Talk stats API](https://developer.zendesk.com/api-reference/voice/talk-api/stats/)
