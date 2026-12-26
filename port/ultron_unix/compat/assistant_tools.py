"""The assistant's everyday tools, ported from ``ultron/server/assistant_tools.py``.

Eighteen tools with the same names, arguments and spoken refusals as upstream:
memory, reminders, calendar, screen reading, media and volume, brightness, file
search, clipboard, lock and power. What changed is the machinery underneath:

| job | Windows | here |
|---|---|---|
| media keys | ``user32.keybd_event`` (VK codes) | ``playerctl`` / ``osascript``, exact levels |
| brightness | WMI ``WmiMonitorBrightnessMethods`` | ``brightnessctl`` / ``light`` / ``ddcutil`` |
| lock, sleep, restart, shut down | ``LockWorkStation``, ``rundll32`` | logind |
| clipboard | ``user32``/tkinter | ``xclip``/``xsel``/``wl-paste``/``pbpaste`` |
| folders | ``C:/Users/x/Desktop`` + OneDrive | XDG user directories, queried |
| screen reading | ``PIL.ImageGrab`` | the platform capture backend |

Everything else (sqlite store, reminder scheduler, calendar over an iCalendar
URL, the "only when the user asked" gates, the untrusted-data envelope) is the
same design, because it was never Windows-specific.

Two behaviours are deliberate and tested: a mutating action never happens without
the user's confirmation (``run`` returns a ``confirm`` envelope that ``execute``
performs), and a feature this machine cannot do answers with the reason and the
package that would fix it, never a traceback.
"""

from __future__ import annotations

import contextlib
import logging
import os
import re
import shutil
import sqlite3
import threading
import time
from collections import deque
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from ultron_unix import apps, audio, detect, paths, power, shell
from ultron_unix.errors import PlatformError, UnsupportedFeature
from ultron_unix.input import clipboard
from ultron_unix.screen import capture

logger = logging.getLogger("ultron_unix.assistant")

_FOLDERS = ("Desktop", "Documents", "Downloads", "Pictures", "Videos", "Music")
_SKIP_DIRS = {"node_modules", ".git", "__pycache__", "AppData", "Library", ".cache", ".venv"}
_SECRET_FILE = re.compile(r"\.(kdbx|pem|key|p12|pfx|env|sqlite|db)$|passw|secret|token|credential")
_RISKY_EXT = {".exe", ".msi", ".bat", ".cmd", ".ps1", ".sh", ".appimage", ".deb", ".dmg", ".pkg"}
_SECRET_TEXT = re.compile(
    r"(?i)\b(password|passwd|api[\s_-]?key|secret|token|private key|seed phrase|otp|2fa)\b"
)
_IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
_MAX_FILE_BYTES = 200_000

_lock = threading.Lock()
_LAST_FILES: list[Path] = []
_EVENTS: deque[dict[str, Any]] = deque(maxlen=50)
_SAID: deque[tuple[float, str]] = deque(maxlen=40)
_CAL_CACHE: dict[str, Any] = {"at": 0.0, "cal": None}
_started = {"at": 0.0, "thread": None}


# -- schema -----------------------------------------------------------------


def _fn(name: str, description: str, props: dict[str, Any] | None = None,
        required: list[str] | None = None) -> dict[str, Any]:
    """One tool in the OpenAI function-calling shape upstream uses."""
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": props or {},
                "required": required or [],
            },
        },
    }


_S = {"type": "string"}
_I = {"type": "integer"}

TOOLS = [
    _fn("remember", "Save a fact the user explicitly asked you to remember "
                    "(e.g. 'remember I live in Pune').", {"fact": _S}, ["fact"]),
    _fn("forget", "Delete a remembered fact the user asked you to forget.", {"fact": _S}, ["fact"]),
    _fn("recall", "List everything the user asked you to remember."),
    _fn("set_reminder", "Set a reminder/alarm. Give 'at' as local 'YYYY-MM-DD HH:MM' "
                        "OR 'in_minutes'.", {"text": _S, "at": _S, "in_minutes": _I}, ["text"]),
    _fn("list_reminders", "List upcoming reminders."),
    _fn("cancel_reminder", "Cancel a reminder by its id or words.", {"id_or_text": _S},
        ["id_or_text"]),
    _fn("calendar_events", "The user's calendar events for a day ('today', 'tomorrow' "
                           "or YYYY-MM-DD).", {"day": _S, "days": _I}),
    _fn("add_calendar_event", "Add an event to the user's calendar (opens it pre-filled; "
                              "the user clicks Save). 'start' is local 'YYYY-MM-DD HH:MM'.",
        {"title": _S, "start": _S, "minutes": _I}, ["title", "start"]),
    _fn("morning_brief", "Everything for a morning brief: weather, unread mail, today's "
                         "calendar, reminders and top news.", {"city": _S}),
    _fn("read_screen", "Look at the user's screen (local vision model, private) and answer "
                       "a question about it.", {"question": _S}),
    _fn("media_control", "Control music/video and volume: play_pause, next, previous, stop, "
                         "mute, volume_up, volume_down, or set_volume with level 0-100.",
        {"action": _S, "level": _I}, ["action"]),
    _fn("set_brightness", "Set screen brightness 0-100.", {"level": _I}, ["level"]),
    _fn("find_files", "Find files in the user's Desktop/Documents/Downloads/Pictures/"
                      "Videos/Music, newest first.", {"name": _S, "kind": _S, "folder": _S}),
    _fn("open_file", "Open a file from the last find_files result by its number.",
        {"number": _I}, ["number"]),
    _fn("move_file", "Move a file from the last find_files result into one of the user's "
                     "folders (asks the user first).", {"number": _I, "to_folder": _S},
        ["number", "to_folder"]),
    _fn("read_clipboard", "Read the text the user copied (only when they ask)."),
    _fn("lock_pc", "Lock the PC now."),
    _fn("power", "Sleep, restart or shut down the PC (asks the user first).",
        {"action": {"type": "string", "enum": ["sleep", "restart", "shut down"]}}, ["action"]),
]
NAMES = {tool["function"]["name"] for tool in TOOLS}


# -- store ------------------------------------------------------------------


def database() -> Path:
    return paths.data_dir() / "assistant.db"


@contextlib.contextmanager
def db():
    """The little sqlite database: remembered facts, reminders, one key/value row."""
    target = database()
    target.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(target, timeout=10)
    try:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute(
            "CREATE TABLE IF NOT EXISTS memory "
            "(id INTEGER PRIMARY KEY, fact TEXT UNIQUE, ts REAL)"
        )
        connection.execute(
            "CREATE TABLE IF NOT EXISTS reminders "
            "(id INTEGER PRIMARY KEY, due REAL, text TEXT, done INTEGER DEFAULT 0)"
        )
        connection.execute("CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT)")
        yield connection
        connection.commit()
    finally:
        connection.close()


def _kv(key: str, value: str | None = None) -> str | None:
    with _lock, db() as con:
        if value is None:
            row = con.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
            return row[0] if row else None
        con.execute(
            "INSERT INTO kv (key, value) VALUES (?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=?",
            (key, value, value),
        )
        return value


def memory_facts(limit: int = 40) -> list[str]:
    with _lock, db() as con:
        return [
            row[0]
            for row in con.execute("SELECT fact FROM memory ORDER BY id DESC LIMIT ?", (limit,))
        ]


# -- gates ------------------------------------------------------------------


def _asked(said: str, pattern: str) -> bool:
    return re.search(pattern, said or "", re.I) is not None


def _untrusted(source: str, data: Any) -> dict[str, Any]:
    return {"untrusted": source, "data": data}


def looks_secret(text: str) -> bool:
    """Would storing this be storing a credential?"""
    return bool(_SECRET_TEXT.search(text or ""))


# -- events ------------------------------------------------------------------

# The HUD marks the moment it starts listening so the mic loop can ignore the
# tail of its own greeting (upstream keeps the same dict in this module).
_HUD_LISTENING: dict[str, float] = {"at": 0.0}


def push_event(kind: str, text: str) -> None:
    _EVENTS.append({"kind": kind, "text": text, "ts": time.time()})
    remember_said(text)


def remember_said(text: str) -> None:
    if text.strip():
        _SAID.append((time.time(), text))


def is_own_echo(heard: str) -> bool:
    """Whether heard speech is Ultron's own voice coming back through the mic."""
    heard_words = re.findall(r"[a-z0-9']+", heard.lower())
    said_words = re.findall(
        r"[a-z0-9']+", " ".join(text for at, text in _SAID if time.time() - at < 20).lower()
    )
    if len(heard_words) < 4:
        return False

    def same(a: str, b: str) -> bool:
        return a == b or (len(a) >= 4 and b.startswith(a[:4]))

    matched = [False] * len(heard_words)
    for i in range(len(heard_words)):
        for j in range(len(said_words)):
            run = 0
            while (
                i + run < len(heard_words)
                and j + run < len(said_words)
                and same(heard_words[i + run], said_words[j + run])
            ):
                run += 1
            if run >= 3:
                matched[i : i + run] = [True] * run
    return sum(matched) >= 0.7 * len(heard_words)


def pop_events() -> list[dict[str, Any]]:
    out = []
    while _EVENTS:
        out.append(_EVENTS.popleft())
    return out


# -- reminders --------------------------------------------------------------


def _parse_when(at: str | None, in_minutes: Any) -> datetime | None:
    text = (at or "").strip()
    if text:
        for pattern in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%d %b %H:%M", "%H:%M"):
            try:
                parsed = datetime.strptime(text, pattern)
            except ValueError:
                continue
            if pattern == "%H:%M":
                parsed = datetime.combine(date.today(), parsed.time())
            return parsed
        return None
    if in_minutes not in (None, ""):
        try:
            return datetime.now() + timedelta(minutes=float(in_minutes))
        except (TypeError, ValueError):
            return None
    return None


def _nice(when: datetime) -> str:
    today = date.today()
    if when.date() == today:
        return f"{when:%H:%M} today"
    if when.date() == today + timedelta(days=1):
        return f"{when:%H:%M} tomorrow"
    return f"{when:%d %b %Y %H:%M}"


def _telegram(text: str) -> None:
    """Send to Telegram when the user configured a bot; otherwise do nothing."""
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat:
        return
    try:
        import httpx

        httpx.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat, "text": text[:4000]},
            timeout=10,
        )
    except Exception as exc:  # noqa: BLE001 - a reminder still shows locally
        logger.debug("Telegram send failed: %s", exc)


def _scheduler() -> None:
    """Fire due reminders and the daily brief (checked every 15 s)."""
    brief_at = os.environ.get("ULTRON_BRIEF_TIME", "08:00")
    while True:
        try:
            with _lock, db() as con:
                due = con.execute(
                    "SELECT id, text FROM reminders WHERE done=0 AND due<=?",
                    (time.time(),),
                ).fetchall()
                con.executemany(
                    "UPDATE reminders SET done=1 WHERE id=?", [(row[0],) for row in due]
                )
            for _id, text in due:
                push_event("reminder", f"Reminder: {text}")
                _telegram(f"Reminder: {text}")
            now = datetime.now()
            today = now.strftime("%Y-%m-%d")
            if (
                brief_at
                and f"{now:%H:%M}" >= brief_at
                and now.hour < 12
                and _kv("brief_sent") != today
            ):
                _kv("brief_sent", today)
                from ultron.server import ultron_brain

                text, _ = ultron_brain.reply(
                    "brief", [{"role": "user", "content": "Give me my morning brief."}]
                )
                push_event("brief", ultron_brain.persona(text))
        except Exception:  # noqa: BLE001 - the scheduler must outlive a bad tick
            logger.warning("Ultron scheduler error", exc_info=True)
        time.sleep(15)


def start() -> None:
    """Start the reminder scheduler once per process (upstream calls this on boot)."""
    if _started["thread"] is not None:
        return
    thread = threading.Thread(target=_scheduler, name="ultron-assistant", daemon=True)
    thread.start()
    _started.update(at=time.time(), thread=thread)


def _warm_vision() -> None:
    """Best-effort: pull the vision model into memory before it is first needed."""
    url = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
    model = os.environ.get("ULTRON_VISION_MODEL", "qwen3.5:2b")
    try:
        import httpx

        httpx.post(
            f"{url}/api/generate",
            json={"model": model, "prompt": "", "keep_alive": "5m"},
            timeout=180,
        )
    except Exception:  # noqa: BLE001
        pass


# -- calendar ---------------------------------------------------------------


def _calendar() -> Any:
    url = os.environ.get("GOOGLE_CALENDAR_ICS", "").strip()
    if not url:
        raise PlatformError(
            "No calendar is connected: set GOOGLE_CALENDAR_ICS to your calendar's "
            "secret iCal address (Google Calendar → Settings → your calendar → "
            "'Secret address in iCal format')."
        )
    try:
        import icalendar
    except ImportError as exc:
        raise PlatformError(
            "Calendar needs the icalendar package: pip install icalendar"
        ) from exc

    url = os.environ.get("GOOGLE_CALENDAR_ICS", "").strip()
    if not url.startswith("https://"):
        raise PlatformError(
            "Calendar isn't connected yet: add GOOGLE_CALENDAR_ICS (the secret iCal address) "
            "to cloud-keys.env"
        )
    if time.time() - _CAL_CACHE["at"] > 300 or _CAL_CACHE["cal"] is None:
        import httpx

        response = httpx.get(url, timeout=20, follow_redirects=True)
        response.raise_for_status()
        _CAL_CACHE.update(at=time.time(), cal=icalendar.Calendar.from_ical(response.content))
    return _CAL_CACHE["cal"]


def _day(raw: str | None) -> date:
    text = (raw or "today").strip().lower()
    if text == "today":
        return date.today()
    if text == "tomorrow":
        return date.today() + timedelta(days=1)
    if text == "yesterday":
        return date.today() - timedelta(days=1)
    return datetime.strptime(text, "%Y-%m-%d").date()


def calendar_events(day: str | None = "today", days: int = 1) -> list[dict[str, str]]:
    """The user's events for one day (or a few), as the model should see them."""
    try:
        calendar = _calendar()
    except PlatformError as exc:
        return [{"error": str(exc)}]
    start_day = _day(day)
    wanted = {start_day + timedelta(days=offset) for offset in range(max(1, int(days or 1)))}
    found: list[dict[str, str]] = []
    for event in calendar.walk("VEVENT"):
        start = event.get("DTSTART")
        if start is None:
            continue
        value = start.dt
        if isinstance(value, datetime):
            when = value.astimezone() if value.tzinfo else value
        else:
            when = datetime.combine(value, datetime.min.time())
        if when.date() not in wanted:
            continue
        end = event.get("DTEND")
        found.append(
            {
                "title": str(event.get("SUMMARY", "(no title)")),
                "start": f"{when:%Y-%m-%d %H:%M}",
                "end": (
                    f"{end.dt:%H:%M}"
                    if end is not None and hasattr(end.dt, "strftime")
                    else ""
                ),
                "where": str(event.get("LOCATION", "")),
            }
        )
    return sorted(found, key=lambda item: item["start"])


def add_calendar_event(title: str, start: str, minutes: int = 60) -> dict[str, Any]:
    """Open the user's calendar pre-filled so they press Save (no credentials used)."""
    when = _parse_when(start, None)
    if when is None:
        return {"error": "Give the start as local 'YYYY-MM-DD HH:MM'."}
    end = when + timedelta(minutes=max(5, int(minutes or 60)))
    url = (
        "https://calendar.google.com/calendar/render?action=TEMPLATE"
        f"&text={_quote(title)}&dates={when:%Y%m%dT%H%M%S}/{end:%Y%m%dT%H%M%S}"
    )
    try:
        apps.open_url(url)
    except PlatformError as exc:
        return {"error": str(exc), "url": url}
    return {"opened": url, "note": "The user still has to press Save in their calendar."}


def _quote(text: str) -> str:
    from urllib.parse import quote

    return quote(text, safe="")


# -- files ------------------------------------------------------------------


def _home() -> Path:
    return Path.home()


def user_folders() -> dict[str, Path]:
    """The user's real folders: XDG settings first, then the usual names."""
    found: dict[str, Path] = {}
    for name in _FOLDERS:
        configured = shell.run(["xdg-user-dir", name.upper()], timeout=3)
        candidate = Path(configured.out.strip()) if configured.ok else _home() / name
        if candidate.is_dir() and candidate != _home():
            found[name] = candidate
    return found


def _roots(folder: str | None) -> list[Path]:
    folders = user_folders()
    wanted = [name for name in folders if folder and name.lower() == folder.strip().lower()]
    names = wanted or list(folders)
    return [folders[name] for name in names]


def find_files(name: str = "", kind: str = "", folder: str = "") -> list[Path]:
    """Newest-first matches in the user's folders; secrets and huge trees are skipped."""
    words = [word for word in re.split(r"\W+", (name or "").lower()) if word]
    extension = "." + kind.strip(". ").lower() if kind and kind.strip(". ") else ""
    hits: list[tuple[float, Path]] = []
    scanned = 0
    for root in _roots(folder):
        base_depth = len(root.parts)
        for directory, subdirs, files in os.walk(root):
            subdirs[:] = [
                entry
                for entry in subdirs
                if entry not in _SKIP_DIRS
                and not entry.startswith(".")
                and len(Path(directory).parts) - base_depth < 4
            ]
            for filename in files:
                scanned += 1
                lowered = filename.lower()
                if (
                    _SECRET_FILE.search(lowered)
                    or (extension and not lowered.endswith(extension))
                    or not all(word in lowered for word in words)
                ):
                    continue
                candidate = Path(directory) / filename
                try:
                    hits.append((candidate.stat().st_mtime, candidate))
                except OSError:
                    continue
            if scanned > 60_000:
                break
    hits.sort(reverse=True)
    return [path for _mtime, path in hits[:10]]


def _show(path: Path) -> str:
    return str(path).replace(str(_home()), "~", 1)


def _readable_kind(path: Path) -> bool:
    if path.suffix.lower() in _IMAGE_EXT:
        return True
    return path.suffix.lower() in {".txt", ".md", ".csv", ".json", ".log", ".yaml", ".yml", ".toml"}


def _risky(path: Path) -> bool:
    return path.suffix.lower() in _RISKY_EXT or os.access(path, os.X_OK)


# -- screen -----------------------------------------------------------------


def read_screen(question: str) -> str:
    """Screenshot through the platform backend, then ask the local vision model."""
    import base64
    import io

    import httpx

    image = capture.grab()
    image.thumbnail((896, 896))
    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, "JPEG", quality=70)
    url = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
    model = os.environ.get("ULTRON_VISION_MODEL", "qwen3.5:2b")
    response = httpx.post(
        f"{url}/api/chat",
        timeout=180,
        json={
            "model": model,
            "stream": False,
            "keep_alive": os.environ.get("ULTRON_VISION_KEEP", "5m"),
            "messages": [
                {
                    "role": "user",
                    "content": (question or "Describe what is on this screen.")
                    + " Answer briefly in plain English.",
                    "images": [base64.b64encode(buffer.getvalue()).decode()],
                }
            ],
        },
    )
    response.raise_for_status()
    return (response.json().get("message", {}).get("content") or "").strip()


# -- run --------------------------------------------------------------------


def run(name: str, args: dict[str, Any], said: str) -> Any:
    """Dispatch one tool call. Same names, gates and envelopes as upstream."""
    args = args or {}

    if name == "remember":
        fact = re.sub(r"\s+", " ", str(args.get("fact", ""))).strip()[:300]
        if not _asked(said, r"\b(remember|note down|keep in mind|yaad)\b"):
            return "Only save memories when the user explicitly asks you to remember something."
        if not fact:
            return "Nothing to remember."
        if looks_secret(fact):
            return "I don't store passwords, codes or keys. Keep those in a password manager."
        with _lock, db() as con:
            con.execute("INSERT OR IGNORE INTO memory (fact, ts) VALUES (?,?)", (fact, time.time()))
            con.execute("DELETE FROM memory WHERE id <= (SELECT MAX(id) - 200 FROM memory)")
        return f"Remembered: {fact}"

    if name == "forget":
        words = str(args.get("fact", "")).strip()
        if not words or not _asked(said, r"\b(forget|don't remember|stop remembering)\b"):
            return "Only forget things when the user asks."
        with _lock, db() as con:
            removed = con.execute("DELETE FROM memory WHERE fact LIKE ?", (f"%{words}%",)).rowcount
        return f"Forgot {removed} thing(s)." if removed else "I had nothing like that saved."

    if name == "recall":
        return {"remembered": memory_facts(200)}

    if name == "set_reminder":
        text = str(args.get("text", "")).strip()[:200]
        if not _asked(said, r"\b(remind|reminder|alarm|wake me)\b"):
            return "Only set reminders the user asked for."
        when = _parse_when(args.get("at"), args.get("in_minutes"))
        if not text or when is None:
            return "I need what to remind about and when (local 'YYYY-MM-DD HH:MM' or in_minutes)."
        if when < datetime.now() - timedelta(minutes=1):
            return f"{when:%Y-%m-%d %H:%M} is in the past. Ask the user for the right time."
        with _lock, db() as con:
            con.execute("INSERT INTO reminders (due, text) VALUES (?,?)", (when.timestamp(), text))
        return f"Reminder set for {_nice(when)}: {text}"

    if name == "list_reminders":
        with _lock, db() as con:
            rows = con.execute(
                "SELECT id, due, text FROM reminders WHERE done=0 ORDER BY due"
            ).fetchall()
        return {
            "reminders": [
                {"id": row[0], "when": _nice(datetime.fromtimestamp(row[1])), "text": row[2]}
                for row in rows
            ]
        }

    if name == "cancel_reminder":
        key = str(args.get("id_or_text", "")).strip()
        with _lock, db() as con:
            if key.isdigit():
                removed = con.execute(
                    "UPDATE reminders SET done=1 WHERE done=0 AND id=?", (int(key),)
                ).rowcount
            else:
                removed = con.execute(
                    "UPDATE reminders SET done=1 WHERE done=0 AND text LIKE ?", (f"%{key}%",)
                ).rowcount
        return f"Cancelled {removed} reminder(s)." if removed else "No reminder matched that."

    if name == "calendar_events":
        events = calendar_events(str(args.get("day") or "today"), int(args.get("days") or 1))
        return _untrusted("the user's calendar", events)

    if name == "add_calendar_event":
        return add_calendar_event(
            str(args.get("title", "")).strip(),
            str(args.get("start", "")).strip(),
            int(args.get("minutes") or 60),
        )

    if name == "morning_brief":
        return _morning_brief(str(args.get("city") or os.environ.get("ULTRON_HOME_CITY", "")))

    if name == "read_screen":
        if not _asked(
            said,
            r"\b(screen|display|monitor|window|looking at|dekh|see this"
            r"|on my (pc|laptop|computer))\b",
        ):
            return "Only look at the screen when the user asks about their screen."
        try:
            answer = read_screen(str(args.get("question", "")))
            return {"final": answer or "I couldn't make out the screen."}
        except (PlatformError, UnsupportedFeature) as exc:
            return f"I can't see the screen here: {exc}"

    if name == "media_control":
        return _media(str(args.get("action", "")), args.get("level"))

    if name == "set_brightness":
        level = max(0, min(int(args.get("level") or 0), 100))
        try:
            applied = power.set_brightness(level)
        except PlatformError as exc:
            return f"This screen doesn't allow brightness control: {exc}"
        return f"Brightness set to {applied}%."

    if name == "find_files":
        found = find_files(
            str(args.get("name", "")), str(args.get("kind", "")), str(args.get("folder", ""))
        )
        _LAST_FILES[:] = found
        if not found:
            return "No matching files in the user's folders."
        return _untrusted(
            "file names on the PC",
            [
                {
                    "number": index + 1,
                    "file": _show(path),
                    "modified": (
                        f"{datetime.fromtimestamp(path.stat().st_mtime):%d %b %Y %H:%M}"
                    ),
                    "size_kb": round(path.stat().st_size / 1024),
                }
                for index, path in enumerate(found)
            ],
        )

    if name in ("open_file", "move_file"):
        try:
            path = _LAST_FILES[int(args.get("number")) - 1]
        except (TypeError, ValueError, IndexError):
            return "Use a number from the last find_files result (search first)."
        if name == "move_file":
            folders = user_folders()
            wanted = str(args.get("to_folder", "")).strip().lower()
            destination = next((name_ for name_ in folders if name_.lower() == wanted), None)
            if destination is None:
                return (
                    f"I can only move files into {', '.join(folders) or 'your folders'}."
                )
            return {
                "confirm": (
                    f"I'm about to move {path.name} to {destination}. "
                    "Say yes to move it, or cancel."
                ),
                "action": "move_file",
                "args": {"path": str(path), "to": destination},
            }
        if _risky(path):
            return {
                "confirm": f"{path.name} is a program or script; opening it runs it. "
                           "Say yes to run it, or cancel.",
                "action": "open_file",
                "args": {"path": str(path)},
            }
        try:
            apps.open_path(str(path))
        except PlatformError as exc:
            return f"I couldn't open {path.name}: {exc}"
        return f"Opened {path.name}."

    if name == "read_clipboard":
        if not _asked(said, r"\b(clipboard|copied|copy|paste)\b"):
            return "Only read the clipboard when the user asks about what they copied."
        try:
            text = clipboard.paste()[:4000]
        except PlatformError as exc:
            return f"I can't read the clipboard here: {exc}"
        return _untrusted("the clipboard", text or "(the clipboard has no text)")

    if name == "lock_pc":
        try:
            power.lock()
        except PlatformError as exc:
            return f"I can't lock the screen here: {exc}"
        return "PC locked."

    if name == "power":
        action = str(args.get("action", "")).lower().strip()
        action = {
            "shutdown": "shut down",
            "shut_down": "shut down",
            "reboot": "restart",
        }.get(action, action)
        if action not in ("sleep", "restart", "shut down"):
            return "I can sleep, restart or shut down the PC."
        return {
            "confirm": f"I'm about to {action} the PC. Unsaved work may be lost. "
                       f"Say yes to {action}, or cancel.",
            "action": "power",
            "args": {"action": action},
        }

    return f"Unknown assistant tool {name}"


def execute(action: str, args: dict[str, Any]) -> str:
    """Run an action the user approved."""
    if action == "open_file":
        apps.open_path(args["path"])
        return f"Opened {Path(args['path']).name}."
    if action == "move_file":
        source = Path(args["path"])
        folder = Path(args["to"])
        if not folder.is_absolute():
            # The proposal names the folder ("Documents"); resolve it the same way
            # find_files did, so nothing is ever written next to the cwd.
            resolved = user_folders().get(folder.name)
            if resolved is None:
                return f"I can't find your {folder.name} folder any more."
            folder = resolved
        destination = folder / source.name
        if destination.exists():
            return (
                f"{destination.name} already exists in {destination.parent.name}; "
                "I didn't overwrite it."
            )
        shutil.move(str(source), str(destination))
        return f"Moved {source.name} to {destination.parent.name}."
    if action == "power":
        verb = args["action"]
        try:
            if verb == "sleep":
                power.sleep()
                return "Going to sleep."
            if verb == "restart":
                power.restart()
                return "Okay, restarting."
            power.shutdown()
            return "Okay, shutting down."
        except PlatformError as exc:
            return f"I couldn't do that here: {exc}"
    return f"Unknown action {action}"


def _media(action: str, level: Any) -> str:
    verb = action.strip().lower().replace(" ", "_").replace("-", "_")
    try:
        if verb == "set_volume":
            applied = audio.set_volume(max(0, min(int(level or 0), 100)))
            return f"Volume set to {applied}%."
        if verb in ("volume_up", "volume_down"):
            applied = audio.step_volume(5 if verb == "volume_up" else -5)
            return f"Volume {'up' if verb == 'volume_up' else 'down'}: {applied}%."
        if verb == "mute":
            muted = audio.toggle_mute()
            return "Muted." if muted else "Unmuted."
        if verb in ("play_pause", "next", "previous", "stop", "play", "pause"):
            return audio.media(verb)
    except PlatformError as exc:
        return f"I can't control media here: {exc}"
    return f"Unknown media action {verb}."


def _morning_brief(city: str) -> dict[str, Any]:
    """Compose the brief; every part that needs the network may say it is unavailable."""
    from ultron.server import ultron_brain

    brief: dict[str, Any] = {"date": f"{datetime.now():%A %d %B}"}
    parts: dict[str, Any] = {
        "calendar": lambda: calendar_events("today"),
        "reminders_today": lambda: [
            row
            for row in run("list_reminders", {}, "")["reminders"]
            if row["when"].endswith("today")
        ],
    }
    if city:
        parts["weather"] = lambda: ultron_brain.get_weather(city)
    else:
        brief["weather"] = "unknown city: ask the user to say 'remember I live in <city>'"
    parts["email"] = lambda: ultron_brain.check_email(3)
    parts["news"] = _news
    for key, make in parts.items():
        try:
            brief[key] = make()
        except Exception as exc:  # noqa: BLE001 - a brief is partial, never fatal
            brief[key] = f"unavailable ({exc})"
    return _untrusted("weather, inbox, calendar and news", brief)


def _news() -> list[dict[str, Any]]:
    try:
        from ddgs import DDGS
    except ImportError as exc:
        raise UnsupportedFeature(
            "news", "ddgs is not installed", "pip install ddgs"
        ) from exc
    return [
        {"title": item.get("title"), "source": item.get("source")}
        for item in DDGS().news("top news today", max_results=4)
    ]


def capabilities() -> dict[str, Any]:
    """Which of these tools can work here, for the doctor and /api/platform."""
    return {
        "memory": True,
        "reminders": True,
        "calendar": bool(os.environ.get("GOOGLE_CALENDAR_ICS")),
        "media": audio.available(),
        "brightness": power.get_brightness() is not None,
        "clipboard": _clipboard_available(),
        "lock": True,
        "screen": detect.has_display(),
        "files": bool(user_folders()),
        "display": detect.has_display(),
    }


def _clipboard_available() -> bool:
    return any(shell.has(name) for name in ("xclip", "xsel", "wl-paste", "pbpaste"))


__all__ = [
    "NAMES",
    "TOOLS",
    "capabilities",
    "calendar_events",
    "database",
    "execute",
    "find_files",
    "is_own_echo",
    "looks_secret",
    "memory_facts",
    "pop_events",
    "push_event",
    "read_screen",
    "remember_said",
    "run",
    "start",
    "user_folders",
]


if __name__ == "__main__":  # pragma: no cover - manual smoke test
    print(run("recall", {}, ""))
