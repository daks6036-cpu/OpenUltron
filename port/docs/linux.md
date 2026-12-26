# Ultron on Linux

## 1. Check the machine

```bash
cd port && python3 -m pip install -e . && ultron-unix-doctor
```

Read the **Capabilities** block first. Every `[no ]` line names the missing
helper and what it unlocks; the **Optional helper commands** block lists the ones
this machine does not have yet.

## 2. Install helpers for the features you want

```bash
# Debian / Ubuntu
sudo apt install wmctrl xdotool tesseract-ocr notify-send \
     pulseaudio-utils playerctl brightnessctl tesseract-ocr-hin python3-pyatspi

# Fedora
sudo dnf install wmctrl xdotool tesseract notify-send pulseaudio-utils \
     playerctl brightnessctl python3-pyatspi

# Arch
sudo pacman -S wmctrl xdotool tesseract libnotify libpulse playerctl \
     brightnessctl python-pyatspi
```

Screenshots: `pip install mss` (or `grim` on Wayland, `scrot` on X11).

## 3. Know your session

| Session | Pointer | Windows | Notes |
|---|---|---|---|
| X11 | full (XTest) | full (wmctrl/xprop) | everything works |
| KDE Wayland | full with `kdotool` | full with `kdotool` | `kdotool` covers focus and geometry |
| sway / i3 | full | full (`swaymsg`) | no extra packages |
| GNOME Wayland | element-based only | activation only | install `ydotool` for input, `python3-pyatspi` for elements |

`echo $XDG_SESSION_TYPE` tells you which one you are in.

## 4. Autostart and background service

```bash
./install/install.sh                    # XDG autostart entry (+ user service)
./install/install.sh --systemd          # systemd --user unit instead
systemctl --user status ultron          # check it
journalctl --user -u ultron -f          # follow logs
```

Both are plain files you can read and edit:

- `~/.config/autostart/ultron.desktop`
- `~/.config/systemd/user/ultron.service`

Remove them with `./install/uninstall.sh`.

## 5. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| "no window backend for session 'wayland'" | GNOME/KDE without `kdotool` | install `kdotool`, or use X11 |
| Clicks do nothing on Wayland | no absolute pointer | `ydotool` (+ `ydotoold`) or element-based clicking |
| OCR returns nothing | `tesseract` missing | `sudo apt install tesseract-ocr` |
| "needs AT-SPI" | `python3-pyatspi` missing | install it, then re-run the doctor |
| Volume says no helper | no PulseAudio/PipeWire CLI | `apt install pulseaudio-utils` |
| Screenshot black under Wayland | compositor blocks capture | use `grim`, or allow the portal prompt |

## Serving it to other machines

Both platforms run the same headless server: FastAPI, WebSocket streaming and the
built web UI over HTTPS with an API key, as a systemd unit or a container.

```bash
python3 -m pip install -e './port[server]'
ultron-unix server init && ultron-unix server check
ultron-unix server run --trust-proxy
```

The full guide — TLS with nginx/Caddy, key rotation, health endpoints, Docker
compose, troubleshooting — is [`server.md`](server.md). Desktop features on a
headless box report themselves unavailable rather than failing; `GET
/api/platform` returns that matrix.
