# Ultron on macOS

## 1. Install helpers

```bash
command -v brew >/dev/null || /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
brew install tesseract espeak-ng brightness
cd port && python3 -m pip install -e . && ultron-unix-doctor
```

`espeak-ng` is the offline voice used for private replies; `brightness` enables
screen-brightness control. Window management, volume, media, notifications,
screenshots and locking use tools macOS already ships.

## 2. Grant the two permissions

macOS requires explicit consent, and the doctor reports which one is missing:

| Permission | Needed for | Where |
|---|---|---|
| **Accessibility** | clicking, typing, reading the element tree, focus | System Settings → Privacy & Security → Accessibility → add your terminal / Ultron |
| **Screen Recording** | screenshots for "what's on my screen?" | System Settings → Privacy & Security → Screen Recording |

Microphone access is prompted on first use by `sounddevice`.

The port does not hide this: `ultron_unix.quartz.trusted()` returns False until
Accessibility is granted, and `windows.elements` reports the reason.

## 3. Autostart

```bash
./install/install.sh            # writes ~/Library/LaunchAgents/com.openultron.ultron.plist
launchctl list | grep openultron
```

Logs: `~/Library/Logs/ultron/`. Remove with `./install/uninstall.sh`.

## 4. App names

"Open Chrome" resolves through `/Applications/*.app` and each bundle's
`Info.plist` (`CFBundleDisplayName`, `CFBundleName`, `CFBundleIdentifier`), so
`Safari`, `safari`, `com.apple.Safari` and `Google Chrome` all work. Whole-word
matches win over partial ones, so `Codex` never opens `CodexBar`.

## 5. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| Clicks/typing do nothing | Accessibility not granted | grant it, restart Ultron |
| Black screenshots | Screen Recording not granted | grant it in System Settings |
| `osascript` "not authorized" | automation consent denied | allow the prompt, or re-add the app |
| Volume/media says nothing is playing | no Music/Spotify running | start one, or use `playerctl`-style apps later |
| `oreport` shows `windows.enumerate` yes but no windows | System Events blocked | Accessibility permission covers this too |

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
