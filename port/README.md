# Ultron on Linux and macOS — the platform port

Ultron's desktop side was written against Win32: UI Automation for the element
tree, `ctypes.windll.user32` for the mouse and keyboard, `winreg` for startup
apps, PowerShell for OCR, a `.cmd` launcher, and Windows services for autostart.
This directory is the port of that layer to **Linux and macOS**, keeping the
same public surface so the rest of Ultron runs unchanged.

`src/ultron` is **not modified**. The port is a separate, installable package
(`ultron-unix`) that either replaces the Windows-bound modules at runtime or is
imported directly.

```
port/
├── ultron_unix/          the ported platform layer
│   ├── detect.py         OS / session (X11, Wayland, Aqua) / desktop detection
│   ├── capabilities.py   what works here, and why not when it doesn't
│   ├── input/            pointer + keyboard: XTest, ydotool/wtype, CoreGraphics
│   ├── screen/           screenshots (mss / grim / scrot / screencapture) + OCR
│   ├── windows/          window list/focus/close: EWMH, sway, KDE, System Events
│   ├── apps/             .desktop reader, .app bundles, launching
│   ├── startup.py        XDG autostart, systemd --user units, LaunchAgents
│   ├── audio.py          volume + media keys
│   ├── power.py          lock, sleep, brightness
│   ├── notify.py         desktop notifications
│   ├── cleanup.py        temp-file cleanup
│   ├── compat/           drop-in modules for ultron.server.*
│   ├── host/             headless server: settings, hardening, TLS/proxy,
│   │                     rate limits, health, deploy CLI
│   ├── activation.py     installs the compat modules under their upstream names
│   └── doctor.py         `ultron-unix-doctor`
├── tests/                hermetic tests: platform layer + hosting layer
├── tools/parity_report.py  inventories every Windows touchpoint in src/
├── install/              install.sh, .desktop, systemd unit, LaunchAgent, uninstall
├── deploy/server/        systemd unit, launchd agent, nginx, Caddy, Dockerfile,
│                         compose, installer
├── docs/                 per-platform setup, plus docs/server.md for hosting
└── PARITY.md             what is ported, what is next, and the deviations
```

## Install

Requirements: Python 3.11+ (`python3 --version`), plus the helper commands for
the features you want — `ultron-unix-doctor` lists exactly which are missing.

```bash
cd port
python3 -m pip install -e .        # the platform layer itself
ultron-unix-doctor                 # what works on this machine, and why not
./install/install.sh               # autostart entry + doctor check
```

Then start Ultron with the ported layer active:

```bash
ultron-unix serve          # same argv as `ultron serve`
ultron-unix doctor         # platform report
ultron-unix server run     # headless server, hardened (docs/server.md)
```

`ultron-unix` activates the port, then hands over to the upstream CLI, so every
other Ultron command works exactly as documented in the main README.

### Helper commands

| Feature | Linux (Debian/Ubuntu) | Linux (Fedora/Arch) | macOS |
|---|---|---|---|
| Window list / focus | `wmctrl`, `xdotool` (X11) | same | built in (`osascript`) |
| Windows on Wayland | `swaymsg` (sway/i3), `kdotool` (KDE) | same | — |
| Pointer + typing on Wayland | `ydotool`, `wtype` | same | — |
| Screenshots | `mss` (pip) or `grim` / `scrot` | same | built in |
| Reading words on screen | `tesseract-ocr` | `tesseract` | `brew install tesseract` |
| Volume / media | `pactl` (or `wpctl`), `playerctl` | same | built in |
| Brightness | `brightnessctl` or `light` | same | `brew install brightness` |
| Lock screen | `loginctl` or `xdg-screensaver` | same | built in |
| Notifications | `notify-send` | same | built in |
| Startup apps | XDG autostart, `systemctl --user` | same | LaunchAgents |
| Element tree (`desktop_elements`) | `python3-pyatspi` | `python3-pyatspi` | Accessibility permission |

Nothing is mandatory: a missing tool removes one capability, with a reason, and
everything else keeps working.

## Run it as a server

The same port, headless, on a VPS or in a container: the real FastAPI app and
WebSocket streaming behind TLS, with an API key, rate limits and a non-root
service. No desktop session is needed; the desktop-only features report
themselves unavailable instead of crashing.

```bash
python3 -m pip install -e './port[server]'     # + fastapi, uvicorn
ultron-unix server init                        # config.toml + 0600 api-key
ultron-unix server check                       # every problem names its fix
ultron-unix server run --trust-proxy           # behind nginx/Caddy
```

`port/deploy/server/` carries the unit file, the launchd agent, nginx and Caddy
configs, a non-root Dockerfile, compose file and an idempotent installer
(`--dry-run` supported). `port/docs/server.md` is the operator guide: TLS, key
rotation, health checks, troubleshooting and a pre-exposure checklist.

### So it cannot expire

```bash
ultron-unix server run --restart always --trust-proxy   # no service manager needed
```

`--restart` keeps the server up in both ways it can go down: the process dying
(restart, with backoff) and the process staying alive while its socket stops
answering (`/healthz` polled every `--health-interval`, restarted after
`--health-misses` misses). The shipped systemd unit (`Restart=always`) and the
macOS LaunchAgent (`KeepAlive`) do the first half themselves and run the
supervisor for the second. `docs/server.md` has the details, the flags and what
the log says when it happens.

Nothing here is a second implementation of Ultron: `create_app()` and
`run_server()` are patched for the duration of a run, so routes, auth, agents,
memory and streaming stay upstream's.

## Two ways to use it

**1. Replace the modules at runtime** (what `ultron-unix` does):

```python
from ultron_unix import activate

activate()   # ultron.server.pc_control now resolves to the ported one

from ultron.server import pc_control
pc_control.run("open_app", {"name": "Firefox"}, "open firefox")
```

**2. Import the ported modules directly:**

```python
from ultron_unix.compat import pc_control
pc_control.run("system_status", {}, "")
```

Ported modules keep their upstream names (`TOOLS`, `NAMES`, `run`, `execute`,
`ocr`, `find`, `asks_for_secret`, `start`, `usage`), which
`tools/parity_report.py` and `tests/test_parity.py` enforce.

## Status

Every Windows-bound module the parity scanner finds in `src/ultron` is ported:
`python3 tools/parity_report.py --strict` exits **0** (9 ported, 0 in progress,
0 planned, 21 already portable), and all 17 hosting surfaces for the headless
server are in place. `PARITY.md` is generated from the same report.

## What changed, conceptually

| Windows | Linux | macOS |
|---|---|---|
| `user32`, `SendInput` | XTest (libX11, ctypes) | `CGEventPost` (CoreGraphics, ctypes) |
| UI Automation tree | AT-SPI2 over D-Bus, OCR-word fallback | OCR-word fallback (no AT-SPI) |
| Start Menu `.lnk` | freedesktop `.desktop` files | `*.app` bundles + Info.plist |
| `winreg` Run / StartupApproved | XDG autostart + `systemctl --user` | `LaunchAgents` plists |
| Windows OCR (PowerShell) | `tesseract` | `tesseract` |
| GDI screenshot | `mss`, `grim`, `scrot` | `screencapture` |
| WASAPI volume (pycaw) | `pactl` / `wpctl` / `amixer` | `osascript` |
| services / Task Scheduler | `systemd --user`, `.desktop` autostart | `launchd` agents |

## Sessions and their limits

Honest limits are part of the port, not a surprise later:

- **Wayland** gives no protocol for warping the pointer or reading its position.
  Pilot therefore clicks **by element** (AT-SPI) instead of by coordinate, and
  `input.absolute_pointer` is reported as unavailable. Where `kdotool` (KDE) or
  `ydotool` is installed, coordinate input works.
- **macOS** needs **Accessibility** permission for clicking/typing and
  **Screen Recording** for screenshots. Without them the doctor says exactly
  which one is missing; nothing fails silently.
- **GNOME on Wayland** does not let other apps enumerate windows. Focus and
  clicks work through accessibility and app activation, but the window list is
  empty; KDE and sway expose it fully.
- **Headless** (SSH, containers): no display features, but the server, memory,
  engines, tools and CLI all still work.

## Tests

```bash
cd port
python3 -m pytest            # no display, no helper binaries required
python3 tools/parity_report.py --strict   # exits 1 while a Windows module is unported
```

The suite fakes the shell (`FakeShell`), the session (`desktop_env`) and the
window manager (`RecordingWindows`), so it runs identically in CI on Linux and
macOS without an X server, a Wayland compositor, or a Mac.

## Continuing the port

`PARITY.md` is the live checklist and `tools/parity_report.py --strict` is the
gate; there is nothing left in it to port. Keeping it that way:

1. A new Windows API in `src/ultron` makes `--strict` fail until it is ported
   and its row says so — that is the whole gate.
2. Porting order follows the scanner, not a wish list: the row's `api` list is
   what the rest of Ultron imports, so the replacement has to keep it.
3. Anything genuinely impossible headless gets a fallback that still works
   (OCR instead of AT-SPI, headless browser instead of a window, a spoken
   sentence instead of an exception) and says which one ran.
