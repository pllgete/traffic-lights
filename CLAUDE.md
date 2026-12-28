# Traffic Lights

A Raspberry Pi polls the Zendesk Talk queue and shows it on two DMX pixel tubes in the Manila hub. **It is live:** agents act on what the lights show. `README.md` is the full guide (hardware, wiring, Zendesk, install, troubleshooting).

## This repo is public

Never put these in a tracked file or a commit message: secrets, IP or MAC addresses, Wi-Fi names, names of people, Pi logs. Those go in `CLAUDE.local.md`, `private/` or `pi-logs/`, which git ignores.

## Commands

```bash
# One-time setup on the Mac (kept outside the repo, because deploying copies the whole folder)
python3 -m venv ~/.venvs/traffic-lights
~/.venvs/traffic-lights/bin/pip install -r requirements.txt pytest

# Tests
~/.venvs/traffic-lights/bin/python -m pytest

# Draw the tubes in the terminal, no hardware or Zendesk needed (runs until Ctrl+C)
~/.venvs/traffic-lights/bin/python -m traffic_lights -c config.example.yaml --demo --simulate
```

`--look <state>` holds one state instead of cycling through them.

## Deploying to the Pi

```bash
scp -r ~/Repos/traffic-lights <user>@traffic-lights.local:~     # on the Mac, on the office network
cd ~/traffic-lights && sudo ./deploy/install.sh                 # on the Pi; safe to re-run
```

- Ask before anything that changes the Pi: deploying, editing its config, restarting, rebooting. Reading logs and status is fine.
- Run the tests first. If the service can't start, systemd **reboots the Pi** after about 6 minutes, and keeps doing so. To stop that loop: `sudo systemctl disable --now traffic-lights`.
- Afterwards, check it: `systemctl status traffic-lights`, `journalctl -u traffic-lights -n 50` and `sudo traffic-lights --check-zendesk`.
- `--demo`, `--look` and `--identify` on the Pi need the service stopped first, because only one program can use the DMX dongle. Start it again afterwards.

## Easy to get wrong

- **`config.example.yaml` is not the live config.** The Pi reads `/etc/traffic-lights/config.yaml`, and `install.sh` never overwrites it. A new setting or changed value has to be edited on the Pi too, so give new settings a safe default in the code.
- **The light rules are written down in several places.** Changing one means updating `states.py` (logic and docstring), `config.example.yaml`, the README tables and the tests. Default looks are in both `app.py` (`DEFAULT_LOOKS`) and `config.example.yaml`.
- **The rules match the NL office's lights on purpose.** `idle`, `waiting`, `queue` and `critical` must mean the same in both offices. Only `closed` and `error` are Manila's own.
- **Failing dark is deliberate.** With no fresh Zendesk data the lights blink purple, and if the Pi dies the tubes go dark. They must never stay green when the data can't be trusted.
- **On the Pi, Python packages come from apt**, not pip. A new dependency needs a line in `deploy/install.sh` as well as `requirements.txt`.
- **Zendesk access is OAuth only** (client credentials, `read` scope). API tokens stop working on 30 Apr 2027, so don't build on them.
