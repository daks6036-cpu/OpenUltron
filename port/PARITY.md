# Port status — Windows → Linux / macOS

This file is the live checklist for porting Ultron's desktop layer off Win32. It
is kept honest by two things that run in CI:

* `python3 tools/parity_report.py --strict` — exits 1 while any file below is
  still marked *next* or *in progress*, and fails if a new Windows-only file
  appears in `src/ultron` without an entry here.
* `tests/test_parity.py` — asserts every ported module keeps the upstream public
  names and call signatures.

As of this commit: **9 ported**, **0 in progress**,
**0 next**, **21 already portable** of the Windows-bound modules,
plus **17 hosting surfaces** for running the same code headless on a server.

## Module map

| Upstream module | Status | Ported module | Notes |
|---|---|---|---|
| `ultron/server/pc_control.py` | ported | `ultron_unix.compat.pc_control` | Start Menu .lnk -> .desktop/.app bundles; winreg Run keys -> XDG autostart, systemd --user, LaunchAgents |
| `ultron/server/screen_text.py` | ported | `ultron_unix.compat.screen_text` | Windows OcrEngine over PowerShell -> tesseract TSV, same [word, x, y, w, h] output |
| `ultron/server/app_tracker.py` | ported | `ultron_unix.compat.app_tracker` | user32 foreground window + GetLastInputInfo -> window backend + XScreenSaver/IOHIDSystem idle |
| `ultron/server/desktop_control.py` | ported | `ultron_unix.compat.desktop_control` | same 7 tools and confirm envelopes; UI Automation -> AT-SPI2 on Linux plus an OCR-word fallback (macOS, Wayland, apps with no tree); pointer/keys/drag -> ultron_unix.input |
| `ultron/server/pilot_mode.py` | ported | `ultron_unix.compat.pilot_mode` | same commands, state and stop rules; Esc watcher -> input.key_down (X11/macOS) plus pointer-move and the HUD stop switch; no floating overlay off Windows, the HUD shows the same state |
| `ultron/ultron_desktop.py` | ported | `ultron_unix.tray` | tray icon, window and winreg autostart -> pystray/Pillow, the browser, XDG autostart or a LaunchAgent; headless reports the reason and points at `server run` |
| `ultron/launcher.py` | ported | `ultron_unix.launcher` | Start Ultron.cmd console launcher and .lnk shortcuts -> `start-ultron` with the same checks, log following and exit codes; shortcuts become `.desktop` entries |
| `ultron/server/assistant_tools.py` | ported | `ultron_unix.compat.assistant_tools` | same 18 tools and confirm envelopes; keybd_event media keys -> playerctl/osascript, LockWorkStation -> logind, KnownFolders -> xdg-user-dir |
| `ultron/server/browser_control.py` | ported | `ultron_unix.compat.browser_control` | same 6 tools, gates and separate profile; Edge/Brave -> Chrome/Chromium/Brave/Edge discovery or Playwright's Chromium, headless with no display |
| `ultron/cli/daemon_cmd.py` | no port needed | — | msvcrt/fcntl lock already split on os.name; has _linux_process_identity |
| `ultron/cli/gui_cmd.py` | no port needed | — | .venv/bin vs Scripts and netstat/-p tcp already branched per platform |
| `ultron/cli/_screen.py` | no port needed | — | PowerShell on Windows, mss/Pillow elsewhere; routing it through ultron_unix.screen is a later cleanup |
| `ultron/cli/__init__.py` | no port needed | — | only reconfigures stdout on Windows |
| `ultron/cli/bench_cmd.py` | no port needed | — | reports the platform, calls nothing platform-specific |
| `ultron/cli/host_cmd.py` | no port needed | — | host presets already tagged linux/darwin/all |
| `ultron/cli/scan_cmd.py` | no port needed | — | remote-access process list is cross-platform |
| `ultron/core/utils.py` | no port needed | — | os.startfile guarded by platform.system() == 'Windows', POSIX path exists |
| `ultron/core/config.py` | no port needed | — | Darwin/Linux memory and CPU discovery already implemented; Windows-only branch is guarded |
| `ultron/memory/store.py` | no port needed | — | msvcrt and fcntl locking branches already present |
| `ultron/server/ultron_brain.py` | no port needed | — | CREATE_NO_WINDOW is read with getattr, so it is 0 off Windows |
| `ultron/server/ultron_safety.py` | no port needed | — | no Windows API |
| `ultron/tools/shell_exec.py` | no port needed | — | environment allow-list already split by os.name |
| `ultron/security/subprocess_sandbox.py` | no port needed | — | sandbox flags already platform-aware |
| `ultron/security/data_boundary_audit.py` | no port needed | — | audit paths already platform-aware |
| `ultron/channels/whatsapp_baileys.py` | no port needed | — | node bridge launcher already POSIX-aware |
| `ultron/connectors/apple_music.py` | no port needed | — | macOS-only connector; runs natively on the target |
| `ultron/engine/apple_fm_shim.py` | no port needed | — | macOS-only shim; target platform |
| `ultron/telemetry/energy_apple.py` | no port needed | — | Apple Silicon energy counters; target platform |
| `ultron/telemetry/energy_rapl.py` | no port needed | — | Linux RAPL counters; target platform |
| `ultron/evals/execution/webchorearena_env.py` | no port needed | — | browser automation only |

"no port needed" means the file already branches on the platform (or only reads
`getattr(subprocess, "CREATE_NO_WINDOW", 0)`, which is 0 off Windows) and was
reviewed line by line rather than rewritten.

## Server hosting surface

Layer 2 takes the *real* upstream application — `ultron serve` → `create_app()` →
`uvicorn` — and adds the production layer around it. Nothing below is a second
app: the factory and the runner are patched for the duration of a run and
restored, so routes, auth, agents, memory and streaming stay upstream's.

| Surface | Where it lives | Evidence | Note |
|---|---|---|---|
| bind, TLS and proxy policy | `ultron_unix.host.settings` | `test_host_settings.py` | refuses keyless or plaintext public binds before a socket opens; flags > env > toml |
| API key storage and rotation | `ultron_unix.host.secrets` | `test_host_secrets.py` | 0600 file, 256-bit key, fingerprint-only logging, constant-time compare |
| headers, request ids, rate and body limits | `ultron_unix.host.middleware` | `test_host_middleware.py` | pure-ASGI middleware so streams pass through; 429 + Retry-After, 413 on chunked bodies |
| liveness, readiness and platform report | `ultron_unix.host.routes` | `test_host_middleware.py` | /healthz and /readyz stay unauthenticated and model-free; /api/platform is keyed |
| built web UI with SPA fallback | `ultron_unix.host.static` | `test_host_middleware.py` | hashed assets immutable, index.html no-store, deep links served, missing assets 404 |
| preflight checks | `ultron_unix.host.probe` | `test_host_probe.py` | every failure names its fix; run before start and by ExecStartPre |
| server command line | `ultron_unix.host.cli` | `test_host_cli.py` | init | check | run | key | env, reachable as `ultron-unix server ...` |
| uvicorn runner and graceful stop | `ultron_unix.host.runner` | `test_host_runner.py` | TLS, forwarded-header trust, timeouts, SIGTERM drain, pid file |
| wrapping upstream create_app/run_server | `ultron_unix.host.hardening` | `test_host_runner.py` | patched for the duration of a run and restored, so the real app stays the app |
| headless capability reporting | `ultron_unix.capabilities` | `test_capabilities.py` | desktop-only features report unavailable instead of raising |
| durable restart (the server must not expire) | `ultron_unix.host.supervisor` | `test_host_supervisor.py` | restart on exit *and* when /healthz stops answering, with backoff and signal forwarding; `--restart always` |
| systemd unit | `port/deploy/server/ultron-server.service` | `test_host_deploy.py` | non-root, ProtectSystem=strict, empty capability set, ExecStartPre check, `Restart=always` + health poll |
| launchd agent (macOS) | `port/deploy/server/com.openultron.server.plist` | `test_host_deploy.py` | `KeepAlive`, `RunAtLoad`, throttle, explicit XDG paths, same `--restart always` |
| nginx TLS termination | `port/deploy/server/nginx.conf` | `test_host_deploy.py` | TLS 1.2/1.3, HSTS, limit_req, WebSocket upgrade map, buffering off |
| Caddy automatic HTTPS | `port/deploy/server/Caddyfile` | `test_host_deploy.py` | certificates, HTTP/3, unbuffered streaming, X-Forwarded-Proto from the proxy only |
| non-root container | `port/deploy/server/Dockerfile` | `test_host_deploy.py` | uid 10001, /healthz healthcheck, read-only compose with dropped capabilities |
| installer and uninstaller | `port/deploy/server/install-server.sh` | `test_host_deploy.py` | idempotent, --dry-run, keeps the key out of the env file |
| operator documentation | `port/docs/server.md` | `test_host_deploy.py` | install, configure, proxy, operate, troubleshoot, security checklist |

Every row is checked by `tests/test_parity.py`: the owner must exist (or import)
and the evidence file must still be there, so a removed artefact fails CI rather
than quietly leaving a stale claim here.

`port/deploy/server/` carries the artefacts an operator installs;
`port/docs/server.md` is the guide. The refusals that make this safe to expose —
no key on a public bind, no plaintext off loopback, no wildcard CORS, no `/docs`
while exposed — are enforced in `ultron_unix.host.settings` before a socket is
opened.

## Capability matrix

What each feature is backed by, per platform. `ultron-unix-doctor` reports the
live version of this table for the machine it runs on.

| Capability | Linux X11 | Linux Wayland | macOS |
|---|---|---|---|
| `apps.list` | `.desktop` scan | `.desktop` scan | `*.app` + Info.plist |
| `apps.launch` | `gio launch` / `gtk-launch` / `xdg-open` | same | `open -a` |
| `system.status` | psutil | psutil | psutil |
| `system.cleanup` | `$TMPDIR`, `/tmp`, `/var/tmp` | same | `$TMPDIR`, `/tmp` |
| `system.idle` | XScreenSaver (libXss) | `xprintidle` if present | `ioreg` HIDIdleTime |
| `startup.manage` | XDG autostart + `systemctl --user` | same | LaunchAgents |
| `windows.enumerate` | `wmctrl` / `xprop` | `swaymsg` (sway/i3), `kdotool` (KDE); GNOME: no | System Events |
| `windows.focus` | `wmctrl -ia` / `xdotool` | `swaymsg focus`, `kdotool` | `tell app to activate` |
| `windows.elements` | AT-SPI2 (`pyatspi`) | AT-SPI2 | `AXUIElement` (Accessibility) |
| `input.pointer` | XTest (libX11) | `ydotool` / `dotool` | CoreGraphics |
| `input.absolute_pointer` | yes | no (protocol limit) | yes |
| `input.keyboard` | XTest | `ydotool` / `wtype` | CoreGraphics |
| `input.type_text` | XTest ASCII + clipboard paste | `wtype` / `ydotool` | CoreGraphics Unicode |
| `screen.capture` | `mss`, `scrot`, `gnome-screenshot` | `mss`, `grim` | `screencapture`, `mss` |
| `screen.ocr` | `tesseract` | `tesseract` | `tesseract` |
| `audio.volume` | `pactl` / `wpctl` / `amixer` | same | `osascript` |
| `audio.media` | `playerctl` | `playerctl` | `osascript` (Music/Spotify) |
| `power.lock` | `loginctl` / `xdg-screensaver` / lockers | same | ⌃⌘Q |
| `power.brightness` | `brightnessctl` / `light` / `ddcutil` | same | `brightness` |
| `notify.send` | `notify-send` | same | `osascript` |
| `tray.icon` | pystray + Pillow | pystray (XWayland/portal) | pystray + Pillow |
| `overlay.orb` | Tk | Tk (needs layer-shell for always-on-top) | Tk |
| `wake_word` | openWakeWord + sounddevice | same | same |

## Intentional deviations

These are deliberate, not accidents. Each is covered by a test.

1. **URL schemes are validated.** Upstream turned `ftp://host/x` into
   `https://ftp://host/x`, which silently opened a different host than the
   caller asked for. The port refuses any explicit non-HTTP(S) scheme
   (`tests/test_pc_control.py::test_open_website_rejects_non_web_urls`).
2. **`system_status` disk keys are platform-neutral.** Windows reported
   `disk_c_free_gb` / `disk_c_used_pct`; the port returns `disk_free_gb` /
   `disk_used_pct` because there is no "C:" elsewhere. All other keys and types
   are identical, so the model's answers do not change shape.
3. **Startup apps carry a `kind`.** Entries report whether they come from XDG
   autostart, a systemd unit or a LaunchAgent, because disabling them needs
   different mechanisms. `name`, `enabled` and `scope` keep upstream's meaning.
4. **`close_app` protects the session, not just Windows.** The protected list
   covers `gnome-shell`, `plasmashell`, `kwin_*`, `sway`, `hyprland`,
   `WindowServer`, `launchd`, PipeWire and friends, plus upstream's list.
5. **Wayland refuses instead of guessing.** Where coordinate input is impossible
   the port raises `UnsupportedFeature` with the reason and the alternative,
   rather than moving the pointer relative and hoping.
6. **`app_tracker.start()` runs anywhere.** Upstream returned immediately off
   Windows; the port samples any graphical session and still skips when idle
   for 2+ minutes.

## Regenerating this file

```bash
python3 tools/parity_report.py            # human-readable table
python3 tools/parity_report.py --json     # machine-readable
python3 tools/parity_report.py --strict   # CI gate
```

When a module is ported, move its entry in `tools/parity_report.py` from
`PLANNED`/`IN_PROGRESS` to `PORTED`, add the replacement's public names to its
`api=[...]` list, and re-run the tests. The parity test will fail until the
replacement really exposes those names.
