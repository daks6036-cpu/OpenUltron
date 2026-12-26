"""Ultron desktop control: real mouse clicks and key presses in any app.

Windows found *where* to click with UI Automation. The port finds it with the
accessibility tree (AT-SPI2 on Linux; on macOS and anywhere that hides its tree,
the OCR fallback reads the words off the window) and then moves the real pointer
and clicks, like a person would — through ``ultron_unix.input``, so the same
code drives X11, Wayland (ydotool/wtype) and macOS CoreGraphics.

Safety (OWASP LLM06) is unchanged from upstream: clicking anything that sounds
destructive or outbound (delete, send, buy, install, ...) and risky key combos
(Alt+F4, Shift+Delete, ...) are only *prepared* (``{"confirm": ...}``) and run
after the user's "yes". Password fields are never typed into.
"""

from __future__ import annotations

import re
import time
from typing import Any

from ultron_unix import detect, elements, input, screen, windows
from ultron_unix.elements import Element
from ultron_unix.errors import PlatformError, UnsupportedFeature
from ultron_unix.windows import Window

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "desktop_elements",
            "description": "List the buttons, links, menus, fields and section headings "
            "visible in a desktop app window (any app), numbered in page order. Use before "
            "desktop_click. The numbers are only ids: 'the first result/video' is the first "
            "one under the matching heading, not #1.",
            "parameters": {
                "type": "object",
                "properties": {
                    "app": {
                        "type": "string",
                        "description": "App name, e.g. Firefox, Files, Settings, gedit; "
                        "empty = the active window",
                    }
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "desktop_click",
            "description": "Really click (with the mouse) an item in a desktop app window: "
            "its number from desktop_elements (id, preferred: exact) or its visible name.",
            "parameters": {
                "type": "object",
                "properties": {
                    "id": {"type": "integer"},
                    "name": {"type": "string"},
                    "app": {"type": "string"},
                    "double": {"type": "boolean"},
                    "right": {"type": "boolean"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "desktop_point",
            "description": "Last resort, by sight: when what you need isn't in desktop_elements "
            "(an icon without a name, a picture, something only visible) or clicks there do "
            "nothing, describe it and Ultron looks at the window and clicks it.",
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {
                        "type": "string",
                        "description": "What it looks like and where, e.g. 'the heart icon "
                        "under the video'",
                    },
                    "app": {"type": "string"},
                    "double": {"type": "boolean"},
                    "right": {"type": "boolean"},
                    "nth": {
                        "type": "integer",
                        "description": "Which one, when the same words are written more than once",
                    },
                },
                "required": ["target"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "desktop_scroll",
            "description": "Turn the mouse wheel over a window, or over some text in it "
            "(e.g. a side list).",
            "parameters": {
                "type": "object",
                "properties": {
                    "direction": {
                        "type": "string",
                        "enum": ["up", "down", "left", "right"],
                    },
                    "steps": {
                        "type": "integer",
                        "description": "Wheel notches, 1-20. Default 3.",
                    },
                    "over": {
                        "type": "string",
                        "description": "Words written where to scroll",
                    },
                    "nth": {
                        "type": "integer",
                        "description": "Which one, if written twice",
                    },
                    "app": {"type": "string"},
                },
                "required": ["direction"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "desktop_drag",
            "description": "Drag with the real mouse from one thing in a window to another.",
            "parameters": {
                "type": "object",
                "properties": {
                    "source": {"type": "string", "description": "What to pick up"},
                    "target": {"type": "string", "description": "Where to drop it"},
                    "source_nth": {"type": "integer", "description": "Which source, if several"},
                    "target_nth": {"type": "integer", "description": "Which target, if several"},
                    "app": {"type": "string"},
                },
                "required": ["source", "target"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "desktop_type",
            "description": "Type text with the real keyboard into a field (its number from "
            "desktop_elements as id, or its name) or the focused field of a desktop app.",
            "parameters": {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "id": {"type": "integer"},
                    "field": {"type": "string"},
                    "app": {"type": "string"},
                },
                "required": ["text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "desktop_keys",
            "description": "Press a real key or shortcut in a desktop app, e.g. 'f12', "
            "'ctrl+s', 'ctrl+shift+i', 'enter', 'alt+tab'.",
            "parameters": {
                "type": "object",
                "properties": {"keys": {"type": "string"}, "app": {"type": "string"}},
                "required": ["keys"],
            },
        },
    },
]
NAMES = {tool["function"]["name"] for tool in TOOLS}

_RISKY = re.compile(
    r"\b(delete|remove|erase|format|uninstall|install|send|post|publish|submit|buy|pay|purchase|"
    r"order|transfer|empty recycle|reset|sign out|log ?out|shut ?down|restart|turn off|allow|"
    r"grant|accept|agree)\b|^close( tab| window)?$",
    re.I,
)
_TEXT_BOXES = {"Edit", "Entry", "TextField", "Document", "ComboBox"}
_RISKY_KEYS = {
    "alt+f4",
    "ctrl+w",
    "ctrl+shift+w",
    "shift+delete",
    "delete",
    "ctrl+shift+delete",
    "ctrl+alt+delete",
    "ctrl+alt+f1",
    "super+l",
}
# Enter in a message or post box sends it, so the "say yes before Send/Post"
# rule must cover the keys too, not only clicks on a button named Send.
_SUBMIT_KEYS = {"enter", "return", "ctrl+enter", "ctrl+return"}
_OUTBOUND = re.compile(
    r"\b(send|post|publish|submit|reply|tweet|comment|share|buy|pay|purchase|"
    r"place order|checkout|check out|transfer)\b",
    re.I,
)
_SEARCH_BOX = re.compile(r"search|address|find|filter|url|go to", re.I)

# Spellings press() treats as the same key, so the approval check sees them too.
_KEY_ALIASES = {
    "control": "ctrl",
    "del": "delete",
    "meta": "super",
    "command": "super",
    "cmd": "super",
}
_MODIFIERS = ("ctrl", "shift", "alt", "super", "win")


def _risky_combo(combo: str) -> bool:
    """Is this a key combo that needs the user's yes?

    Normalised first (aliases, modifier order, empty parts), because press()
    accepts 'f4+alt' or 'control+w' just like the canonical spelling.
    """
    keys = [_KEY_ALIASES.get(k.strip(), k.strip()) for k in combo.split("+") if k.strip()]
    mods = sorted((k for k in keys if k in _MODIFIERS), key=_MODIFIERS.index)
    rest = [k for k in keys if k not in _MODIFIERS]
    canonical = "+".join("super" if part == "win" else part for part in mods + rest)
    return canonical in _RISKY_KEYS


# -- real input --------------------------------------------------------------------


def HALT() -> bool:
    """Pilot sets this to its stop switch for a run: once true, no more real input."""
    return False


GLIDE = False
# Pilot's floating cursor state. Off Windows there is no overlay to draw it, so
# these values are only what the HUD reports (pilot_mode reads them).
CURSOR: dict[str, Any] = {
    "x": 0.0,
    "y": 0.0,
    "state": "idle",
    "verb": "",
    "label": "",
    "step": 0,
    "typed": "",
    "target": None,
    "target_t": 0.0,
    "click_t": 0.0,
    "hidden": False,
    "linger": 0.0,
}


def _resolve(target: Any) -> Window | None:
    """A Window from anything callers pass: a Window, a window id, or an app name."""
    if isinstance(target, Window):
        return target
    if target is None:
        return None
    text = str(target).strip()
    if not text:
        return None
    for window in windows.list_windows():
        if window.id == text:
            return window
    return windows.find(app=text) or windows.find(title=text)


def focus(target: Any = None) -> bool:
    """Bring a window to the front and give it keyboard focus."""
    window = _resolve(target) if target is not None else windows.active()
    if window is None:
        return False
    try:
        return windows.focus(window)
    except UnsupportedFeature:
        return False


def press(combo: str) -> None:
    """Press e.g. 'f12', 'ctrl+shift+i' with real key events."""
    input.press(combo)


def _glide(x: int, y: int) -> None:
    """Fly the pointer to (x, y) on a short arc: Pilot mode shows where it acts."""
    try:
        x0, y0 = input.position()
    except UnsupportedFeature:
        input.move(int(x), int(y))
        return
    steps = 12
    for i in range(1, steps + 1):
        CURSOR.update(x=x0 + (x - x0) * i / steps, y=y0 + (y - y0) * i / steps)
        input.move(round(x0 + (x - x0) * i / steps), round(y0 + (y - y0) * i / steps))
        time.sleep(0.01)


def click_at(x: int, y: int, *, double: bool = False, right: bool = False) -> None:
    """Move the real mouse to screen point (x, y) and click."""
    if GLIDE:
        _glide(int(x), int(y))
        if HALT():
            return
        CURSOR.update(x=x, y=y, state="click", click_t=time.time())
    input.click(int(x), int(y), button="right" if right else "left", double=double)


def scroll(x: int, y: int, direction: str, steps: int) -> None:
    """Turn the real mouse wheel at screen point (x, y)."""
    if direction in ("up", "down"):
        input.scroll(-steps if direction == "up" else steps, x=int(x), y=int(y))
        return
    input.scroll_horizontal(
        steps if direction == "right" else -steps, x=int(x), y=int(y)
    )


def drag(start: tuple[int, int], end: tuple[int, int]) -> None:
    """Hold the left button from *start* to *end*. The button is always let go."""
    input.drag(start, end)


def type_text(text: str, newline: str = "enter") -> None:
    """Type any text with real key events (no clipboard involved).

    *newline* is the key a line break becomes: shift+enter where Enter would send.
    """
    for index, line in enumerate(text.split("\n")):
        if index:
            press(newline)
        if HALT():
            return
        if line:
            if GLIDE:
                CURSOR.update(state="typing", typed=CURSOR["typed"] + line)
            input.type_text(line)


# -- accessibility tree ------------------------------------------------------------


def _window(app: str) -> Window | None:
    """Top-level window for *app* (process or title match), or the active one."""
    want = (app or "").lower().strip()
    if not want or want in {"active", "current", "this"}:
        front = windows.active()
        return front if front is not None else _first_window()
    if want in _BROWSER_ALIASES:
        window = windows.find(app=_BROWSER_ALIASES[want])
        if window is not None:
            return window
    return windows.find(app=want) or windows.find(title=want)


def _first_window() -> Window | None:
    found = windows.list_windows()
    return found[0] if found else None


_APPS = {
    "edge": "firefox",
    "microsoft edge": "firefox",
    "chrome": "chrome",
    "file explorer": "files",
    "explorer": "nautilus",
    "settings": "settings",
    "vs code": "code",
    "vscode": "code",
    "calculator": "calculator",
    "notepad": "gedit",
    "terminal": "terminal",
}
_BROWSER_ALIASES = {
    "edge": "firefox",
    "microsoft edge": "firefox",
}


def _ours(window: Window) -> bool:
    """Ultron's own window, never "the user's browser"."""
    return window.app.strip().lower() in {"ultron", "openultron"}


def _front() -> Window | None:
    """The window in front, skipping Ultron's own."""
    front = windows.active()
    if front is not None and not _ours(front):
        return front
    for window in windows.list_windows():
        if not _ours(window):
            return window
    return front


def app_window(app: str) -> str | None:
    """The app's own window id if it is already open (upstream returned an HWND)."""
    want = app.lower().strip()
    return windows.app_window(want)


_HWNDS: dict[str, str] = {}


def _find_hwnd(want: str, alias: str = "", min_rank: int = 1) -> str | None:
    """Window id for *want*: the app itself beats a window merely mentioning it.

    Kept for ``pc_control``, which asks whether a site is already showing.
    """
    want_l = (want or "").strip().lower()
    alias_l = (alias or want_l).strip().lower()
    if not want_l:
        return None
    cached = _HWNDS.get(want_l) if min_rank == 1 else None
    if cached:
        for window in windows.list_windows():
            if window.id == cached:
                return cached
    best: tuple[int, str] | None = None
    for window in windows.list_windows():
        if _ours(window):
            continue
        title = window.title.lower()
        app = window.app.lower()
        exe_hit = bool(alias_l) and alias_l in app
        rank = (
            4
            if exe_hit and want_l in title
            else 3
            if title == want_l
            else 2
            if exe_hit
            else 1
            if want_l in title
            else 0
        )
        if rank >= min_rank and (best is None or rank > best[0]):
            best = (rank, window.id)
    if best is None:
        return None
    if min_rank == 1:
        _HWNDS[want_l] = best[1]
    return best[1]


def switch_to_tab(site: str) -> bool:
    """Bring forward a browser window already showing *site*; False if none."""
    name = site.lower().removeprefix("www.").split(".")[0]
    if len(name) < 3:
        return False
    return windows.switch_to_tab(site)


def _elements(window: Window, limit: int = 120) -> list[Element]:
    return elements.list(window)[:limit]


# What desktop_elements last showed the model per window: "#12" means this list.
_SHOWN: dict[str, list[Element]] = {}


def shown_name(app: str, n: Any) -> str:
    """The name of item #n as last listed for *app* (for logs and tests)."""
    window = _window(app)
    shown = _SHOWN.get(window.id, []) if window is not None else []
    return shown[n - 1].name if isinstance(n, int) and 1 <= n <= len(shown) else ""


def _numbered(window: Window, n: Any) -> tuple[Element | None, str]:
    """Item #n as last shown, re-read now: refused (stale) if it moved or went away."""
    shown = _SHOWN.get(window.id) or []
    if not isinstance(n, int) or not 1 <= n <= len(shown):
        return None, f"There is no item #{n}. Call desktop_elements to see the numbered list."
    was = shown[n - 1]
    now = next(
        (
            element
            for element in elements.list(window)
            if (element.name, element.role) == (was.name, was.role)
            and abs(element.x - was.x) <= 12
            and abs(element.y - was.y) <= 12
        ),
        None,
    )
    if now is None:
        return None, (
            f"#{n} “{was.name}” is no longer there: the window changed. "
            "Call desktop_elements again and use the new numbers."
        )
    return now, ""


def _texts(window: Window, limit: int = 15) -> list[str]:
    """Short text the window shows (a calculator's result, a dialog's message)."""
    out: list[str] = []
    for element in elements.list(window):
        name = element.name.strip()
        if (
            element.role in {"Text", "Label", "Heading"}
            and 0 < len(name) <= 120
            and any(ch.isalnum() for ch in name)
            and name not in out
        ):
            out.append(name)
            if len(out) >= limit:
                break
    return out


def _picture(window: Window) -> tuple[Any, tuple[int, int, int, int]] | None:
    """The window as it shows on screen, and where that is on the desktop."""
    rect = window.rect
    if not rect or rect[2] <= 0 or rect[3] <= 0:
        return None
    focus(window)
    try:
        CURSOR["hidden"] = True
        time.sleep(0.2)
        return screen.capture.grab(bbox=rect), rect
    except UnsupportedFeature:
        return None
    finally:
        CURSOR["hidden"] = False


def _read(window: Window) -> tuple[list[list[list]] | None, int, int]:
    """The words written in the window (None: couldn't read), and its corner."""
    shot = _picture(window)
    if shot is None:
        return None, 0, 0
    img, box = shot
    return screen.read_text.ocr(img), box[0], box[1]


_POINT = (
    "Small numbered red tags mark the clickable things in this screenshot of a window. "
    'Which tag number is on: "{t}"? Reply with only the number, or NONE if it isn\'t there.'
)


def _locate(window: Window, target: str) -> tuple[int, int] | None:
    """Screen point of a described target, by sight.

    Free vision models can't place pixels but can read a number, so every control
    gets a numbered tag on the screenshot and the model names the tag. Only this
    window's picture is sent, never logged.
    """
    import base64
    import io

    from PIL import ImageDraw, ImageFont
    from ultron.server import vision_mode

    marks = [element for element in elements.list(window) if element.role != "Heading"][:150]
    if not marks:  # nothing to put a number on, so the picture stays on this PC
        return None
    shot = _picture(window)
    if shot is None:
        return None
    img, box = shot
    draw, font = ImageDraw.Draw(img), ImageFont.load_default(size=15)
    for n, element in enumerate(marks, 1):
        x, y = element.x - element.w // 2 - box[0], element.y - element.h // 2 - box[1]
        text_width = draw.textlength(str(n), font=font)
        draw.rectangle((x, y, x + text_width + 4, y + 16), fill=(220, 0, 0))
        draw.text((x + 2, y), str(n), fill="white", font=font)
    scale = min(1.0, 1600 / img.width)
    if scale < 1:
        img = img.resize((round(img.width * scale), round(img.height * scale)))
    buffer = io.BytesIO()
    img.save(buffer, "JPEG", quality=85)
    try:
        said = vision_mode.look(
            base64.b64encode(buffer.getvalue()).decode(),
            target,
            prompt=_POINT.format(t=target),
            local=False,
        )
    except (PlatformError, UnsupportedFeature):
        return None
    found = re.search(r"\d+", said or "")
    if not found or not 1 <= int(found[0]) <= len(marks):
        return None
    hit = marks[int(found[0]) - 1]
    return hit.x, hit.y


def _spot(
    window: Window, target: str, nth: Any = None, arg: str = "nth", read: Any = None
) -> Any:
    """Where to act for *target*: (x, y, what is written there), else why not.

    Written words first (read on this PC), then the numbered picture.
    """
    lines, left, top = read or _read(window)
    lines = lines or []
    hits = screen.read_text.find(lines, target)
    if hits:
        if isinstance(nth, int) and 1 <= nth <= len(hits):
            hits = [hits[nth - 1]]
        if len(hits) > 1:  # the lines are text off the screen: handed over as data
            return {
                "untrusted": "the window",
                "data": {
                    "problem": f"“{target}” is written {len(hits)} times. Call again with {arg}.",
                    "lines, top to bottom": [hit[2][:60] for hit in hits],
                },
            }
        x, y, line = hits[0]
        return left + x, top + y, line
    tree = elements.list(window)
    if any(element.password for element in tree) or screen.read_text.asks_for_secret(lines):
        return "A password field is on screen, so I won't send a picture of it. Click it yourself."
    at = _locate(window, target)
    if at is None:
        return f"I looked but couldn't see “{target}” in {window.title}."
    seen = next((element.name for element in tree if (element.x, element.y) == at), "")
    return at[0], at[1], seen


def _reads(written: str) -> str:
    """For the question: what is really written there."""
    return f" (it reads “{written[:60]}”)" if written else ""


_CHANGED = "The window changed since I asked, so I did nothing. Ask me again."
_DROP_RISKY = re.compile(r"\b(recycle bin|trash|bin)\b", re.I)


def _point(window: Window, app: str, args: dict[str, Any]) -> Any:
    """Find a described target by sight and click it."""
    target = str(args.get("target", "")).strip()[:200]
    if not target:
        return "Say what to click."
    spot = _spot(window, target, args.get("nth"))
    if not isinstance(spot, tuple):
        return spot
    x, y, written = spot
    payload = {
        "name": target,
        "app": app,
        "at": [x, y],
        "double": bool(args.get("double")),
        "right": bool(args.get("right")),
    }
    if _RISKY.search(target) or _RISKY.search(written):
        del payload["at"]  # looked for again after the yes: the window may have moved
        payload.update(find=target, nth=args.get("nth"), seen=written)
        return {
            "confirm": f"I'm about to click “{target}” in {window.title}{_reads(written)}. "
            "That may delete, send, buy, install or change something. Say yes to click it, "
            "or cancel.",
            "action": "click",
            "args": payload,
        }
    return execute("click", payload)


def _ends(window: Window, args: dict[str, Any]) -> Any:
    """Both ends of a drag as a list, or why not."""
    read = _read(window)  # one picture for both ends: reading takes 1-2 s
    ends = []
    for side in ("source", "target"):
        spot = _spot(window, args[side], args.get(f"{side}_nth"), f"{side}_nth", read)
        if not isinstance(spot, tuple):
            return spot
        ends.append(spot)
    return ends


def _drag(window: Window, app: str, args: dict[str, Any]) -> Any:
    source = str(args.get("source", "")).strip()[:200]
    target = str(args.get("target", "")).strip()[:200]
    if not source or not target:
        return "Say what to drag and where to drop it."
    ends = _ends(window, args)
    if not isinstance(ends, list):
        return ends
    nths = {key: args.get(key) for key in ("source_nth", "target_nth")}
    seen = [ends[0][2], ends[1][2]]
    payload = {"source": source, "target": target, "app": app, **nths, "seen": seen}
    words = [source, target, ends[0][2], ends[1][2]]
    if any(_RISKY.search(word) or _DROP_RISKY.search(word) for word in words):
        return {
            "confirm": f"I'm about to drag “{source}”{_reads(seen[0])} onto “{target}”"
            f"{_reads(seen[1])} in {window.title}. That may delete, send or move something. "
            "Say yes to drag it, or cancel.",
            "action": "drag",
            "args": payload,
        }
    drag(ends[0][:2], ends[1][:2])
    return f"Dragged “{source}” onto “{target}” in {window.title}."


def _scroll(window: Window, args: dict[str, Any]) -> Any:
    direction = str(args.get("direction", "")).lower()
    if direction not in ("up", "down", "left", "right"):
        return "Say which way: up, down, left or right."
    try:
        steps = max(1, min(int(args.get("steps") or 3), 20))
    except (TypeError, ValueError):
        steps = 3
    over = str(args.get("over", "") or "").strip()[:200]
    if over:
        spot = _spot(window, over, args.get("nth"))
        if not isinstance(spot, tuple):
            return spot
        x, y = spot[:2]
    else:
        if not focus(window):
            return f"The desktop wouldn't let me focus {window.title}."
        rect = window.rect
        if not rect:
            return f"I can't tell where {window.title} is on the screen."
        x, y = rect[0] + rect[2] // 2, rect[1] + rect[3] // 2
    try:
        scroll(x, y, direction, steps)
    except UnsupportedFeature as exc:
        return f"I can't scroll {direction} here: {exc}"
    return f"Scrolled {direction} in {window.title}."


def _window_ids() -> set[str]:
    try:
        return {window.id for window in windows.list_windows()}
    except UnsupportedFeature:
        return set()


def _dialogs(before: set[str]) -> set[str]:
    """Windows that opened over the one we acted in (a file picker, a prompt)."""
    return _window_ids() - before


def _enter_sends(window: Window) -> str:
    """What pressing Enter here could send or submit: the reason, else "".

    Enter in a text box (not a search or address box) sends, posts or submits on
    a web page, and in an app that shows a Send/Post-style button (chat apps,
    mail). It doesn't in a calculator, a list, a search box or a text editor.
    """
    focused = elements.focused()
    if focused is None:
        return ""
    if focused.role not in _TEXT_BOXES:
        return ""
    name = focused.name.strip()
    if _SEARCH_BOX.search(name):
        return ""
    for element in elements.list(window):
        if element.role not in _TEXT_BOXES and _OUTBOUND.search(element.name):
            return f"the “{element.name[:40]}” button"
    return f"the text box “{name[:40]}”" if name else ""


def _find(window: Window, name: str) -> Element | None:
    want = name.lower().strip()
    for fresh in (False, True):
        exact = partial = None
        tree = elements.list(window)
        for element in tree:
            label = element.name.lower().strip()
            if label == want:
                exact = element
                break
            if want in label and (partial is None or len(label) < len(partial.name)):
                partial = element  # the tightest match: a link, not the list holding it
        # A partial match only from a fresh read: a saved list from before the last
        # click still says "Unmute" when the user now wants "Mute".
        if exact or (partial and fresh):
            return exact or partial
        if fresh:
            break
        time.sleep(0.2)
    return None


# -- tools -------------------------------------------------------------------------


def _no_display() -> str:
    return (
        "There is no desktop session here (this is a headless server), so I can't click "
        "or type in apps. Run Ultron on the PC whose screen you want driven, or use the "
        "browser tools for web pages."
    )


def run(name: str, args: dict[str, Any], said: str) -> Any:
    app = str(args.get("app", "") or "")
    if not detect.has_display():
        return _no_display()
    if name == "desktop_keys":
        combo = str(args.get("keys", "")).strip().lower().replace(" ", "")
        if _risky_combo(combo):
            return {
                "confirm": f"I'm about to press {combo} in {app or 'the active window'}. "
                "That can close or delete things. Say yes to press it, or cancel.",
                "action": "keys",
                "args": {"keys": combo, "app": app},
            }
        if combo in _SUBMIT_KEYS:
            window = _window(app)
            why = _enter_sends(window) if window is not None else ""
            if why:
                return {
                    "confirm": f"I'm about to press {combo} in {window.title}. With {why} "
                    "there, that may send, post or submit what's typed. Say yes to press it, "
                    "or cancel.",
                    "action": "keys",
                    "args": {"keys": combo, "app": app},
                }
        return execute("keys", {"keys": combo, "app": app})

    window = _window(app)
    if window is None:
        return f"I can't see a window for {app or 'the active app'}. Is it open?"

    if name == "desktop_elements":
        shown = _SHOWN[window.id] = _elements(window)
        items = [f"#{i} {element.role} {element.name[:60]}" for i, element in enumerate(shown, 1)]
        page: dict[str, Any] = {"window": window.title, "elements": items}
        if texts := _texts(window):
            page["text"] = texts
        return {"page": page}  # untrusted, like a web page

    if name == "desktop_click":
        if args.get("id") is not None:
            control, why = _numbered(window, args["id"])
            if control is None:
                return why
            target = control.name
        else:
            target = str(args.get("name", "")).strip()[:100]
            control = _find(window, target) if target else None
        if control is None:
            return (
                f"I couldn't find “{target}” in {window.title}. Try desktop_elements to see "
                "what's there, or desktop_point to find it by sight."
            )
        payload = {
            "name": control.name,
            "app": app,
            "double": bool(args.get("double")),
            "right": bool(args.get("right")),
        }
        # A text box named "Post body" only takes typing; buttons and links act.
        if control.role not in _TEXT_BOXES and _RISKY.search(control.name or target):
            return {
                "confirm": f"I'm about to click “{control.name}” in {window.title}. That may "
                "delete, send, buy, install or change something. Say yes to click it, or cancel.",
                "action": "click",
                "args": payload,
            }
        return execute("click", {**payload, "at": [control.x, control.y]})  # this one

    if name == "desktop_point":
        return _point(window, app, args)
    if name == "desktop_scroll":
        return _scroll(window, args)
    if name == "desktop_drag":
        return _drag(window, app, args)

    if name == "desktop_type":
        text = str(args.get("text", ""))[:2000]
        field = str(args.get("field", "") or "").strip()
        if re.search(r"pass(word|code)|\bpin\b|otp|cvv|card number", field, re.I):
            return "I don't type passwords, PINs, codes or card numbers. Please type that yourself."
        control: Element | None = None
        if args.get("id") is not None:
            control, why = _numbered(window, args["id"])
            if control is None:
                return why
            field = control.name
        elif field:
            control = _find(window, field)
        if field:
            if control is None:
                return f"I couldn't find a field called {field} in {window.title}."
            if control.password:
                return "That's a password field, so I won't type into it. Please type it yourself."
            focus(window)
            click_at(control.x, control.y)
        elif not focus(window):
            return f"The desktop wouldn't let me focus {window.title}."
        focused = elements.focused()
        if focused is not None and focused.password:
            return "The focused field is a password field, so I won't type into it."
        tree = elements.list(window)
        if any(element.password for element in tree):
            return "A password field is on screen, so I won't type. Please type it yourself."
        if tree and not any(element.text_box for element in tree):
            # no text boxes to ask about: read the labels instead
            lines = _read(window)[0]
            if lines is None or screen.read_text.asks_for_secret(lines):
                return (
                    "I can't rule out a password field in this window, so I won't type. "
                    "Please type it yourself."
                )
        # A line break must not send a half-typed message: where Enter sends,
        # break lines with Shift+Enter (a new line in chats, X and comment boxes).
        newline = "shift+enter" if "\n" in text and _enter_sends(window) else "enter"
        type_text(text, newline=newline)
        return f"Typed into {field or window.title}."

    return f"Unknown desktop tool {name}"


def windows_static() -> bool:
    """Whether any window can be enumerated at all on this box."""
    try:
        return bool(windows.list_windows())
    except UnsupportedFeature:
        return False


def execute(action: str, args: dict[str, Any]) -> str:
    window = _window(args.get("app", ""))
    if action == "keys":
        if window is not None and not focus(window):
            return f"The desktop wouldn't let me focus {window.title}."
        try:
            press(args["keys"])
        except (PlatformError, ValueError) as exc:
            return f"I couldn't press {args['keys']}: {exc}"
        return f"Pressed {args['keys']}" + (
            f" in {window.title}." if window is not None else "."
        )
    if action == "drag":
        if window is None:
            return "That window is gone."
        ends = _ends(window, args)
        if not isinstance(ends, list) or [end[2] for end in ends] != args["seen"]:
            return _CHANGED
        drag(ends[0][:2], ends[1][:2])
        return f"Dragged “{args['source']}” onto “{args['target']}” in {window.title}."
    if action == "click":
        if window is None:
            return "That window is gone."
        if args.get("find"):
            spot = _spot(window, args["find"], args.get("nth"))
            if not isinstance(spot, tuple) or spot[2] != args["seen"]:
                return _CHANGED
            args = {**args, "at": list(spot[:2])}
        if args.get("at"):  # just checked: the very item asked for, not a namesake
            control = Element(args["name"], "", *args["at"])
        else:  # after a "yes": find it again, it may have moved
            control = _find(window, args["name"])
        if control is None:
            return f"“{args['name']}” is no longer there."
        before_ids = _window_ids()
        before_names = [element.name for element in elements.list(window)]
        focus(window)
        click_at(
            control.x,
            control.y,
            double=args.get("double", False),
            right=args.get("right", False),
        )
        # Say whether it worked, so the brain doesn't report "done" on a click that
        # did nothing. Look a few times: pages swap a second or two later.
        changed = False
        for _ in range(0 if GLIDE else 5):
            time.sleep(0.5)
            changed = [e.name for e in elements.list(window)] != before_names
            if changed:
                break
        new = _dialogs(before_ids)
        if new:  # e.g. a file picker opened over the page
            return (
                f"Clicked “{control.name}”; a new window opened over it. If the user didn't "
                "ask for that, close it with desktop_keys esc."
            )
        if GLIDE:
            return f"Clicked “{control.name}” in {window.title}."
        return f"Clicked “{control.name}” in {window.title}" + (
            "; the window changed. If that was all the user asked, stop and say so."
            if changed
            else ", but nothing on the screen changed."
        )
    return f"Unknown desktop action {action}"
