"""Ultron browser control: a visible, separate browser with its own profile.

The user signs in to sites once, by hand, in this window; Ultron reuses those
sessions but never types passwords (password fields are refused in code) and
never touches the user's everyday browser profile.

Safety (OWASP LLM01/LLM06) is upstream's: page text is untrusted, opening a
site the user didn't name and clicking anything that looks like
buy/pay/send/delete/submit is only *prepared* (``{"confirm": ...}``) and runs
after the user's "yes".

Playwright's sync API is bound to one thread, so a single worker thread owns the
browser and other threads hand it jobs through a queue. The same Playwright code
drives Chromium on Linux, Chrome/Brave/Edge on macOS and, on a headless server
with no display, runs the browser headless — everything below the page still
works, only the window is invisible.
"""

from __future__ import annotations

import os
import queue
import re
import shutil
import threading
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

from ultron_unix import detect, paths
from ultron_unix.errors import PlatformError, UnsupportedFeature

PROFILE_DIR = paths.config_dir() / "browser-profile"

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "browser_open",
            "description": (
                "Open a URL in Ultron's OWN separate browser window (not signed in to the "
                "user's accounts). Only when the user says 'your browser'/'Ultron browser', "
                "or for DevTools (F12). For the user's own browser (Firefox, 'my browser', "
                "a page already open) use open_website, desktop_elements and desktop_click."
            ),
            "parameters": {
                "type": "object",
                "properties": {"url": {"type": "string"}},
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_read",
            "description": "Read the current page in Ultron's browser: title, URL, visible "
            "text and the clickable buttons/links.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_click",
            "description": "Click a button or link on the current page by its visible text.",
            "parameters": {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_type",
            "description": "Type text into a field on the current page, found by its label or "
            "placeholder; optionally press Enter after.",
            "parameters": {
                "type": "object",
                "properties": {
                    "field": {"type": "string"},
                    "text": {"type": "string"},
                    "press_enter": {"type": "boolean"},
                },
                "required": ["field", "text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_key",
            "description": "Press a key in the page, e.g. Enter, Tab, Escape, PageDown, "
            "PageUp, ArrowDown.",
            "parameters": {
                "type": "object",
                "properties": {"key": {"type": "string"}},
                "required": ["key"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_devtools",
            "description": "Open the browser developer tools (F12) for the current page.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
]
NAMES = {tool["function"]["name"] for tool in TOOLS}

_RISKY_CLICK = re.compile(
    r"\b(buy|pay|purchase|order|checkout|place order|book|donate|subscribe|send|post|publish|"
    r"submit|delete|remove|transfer|confirm|accept|agree|sign out|log ?out|unsubscribe|"
    r"withdraw|deposit)\b",
    re.I,
)
_KEYS = {
    "enter",
    "tab",
    "escape",
    "pagedown",
    "pageup",
    "arrowdown",
    "arrowup",
    "arrowleft",
    "arrowright",
    "home",
    "end",
    "backspace",
    "space",
    "f5",
}

# Channels Playwright can launch by name; anything else is a path to a binary.
_CHANNELS = {"chrome", "chromium", "msedge", "chrome-beta", "msedge-beta"}
_BINARIES = (
    "google-chrome",
    "google-chrome-stable",
    "chromium",
    "chromium-browser",
    "brave-browser",
    "microsoft-edge",
)
# A host that is really an address: letters, digits, dots and dashes, plus
# localhost. "not a url" is refused before anything tries to load it.
_HOST = re.compile(r"(?:[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?\.)+[A-Za-z]{2,}|localhost")
_MAC_BINARIES = {
    "chrome": "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "brave": "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
    "edge": "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
}


def _browser_binary() -> dict[str, str]:
    """The browser to drive, and Ultron's own profile (never the user's).

    Preferences, like upstream's "Edge if installed, else Brave": a real branded
    build first (its own codecs and site sign-ins behave), Playwright's bundled
    Chromium when none is installed. ``ULTRON_BROWSER_BINARY`` / ``_CHANNEL``
    override both.
    """
    wanted = os.environ.get("ULTRON_BROWSER_BINARY", "").strip()
    if wanted:
        return {"executable_path": wanted}
    channel = os.environ.get("ULTRON_BROWSER_CHANNEL", "").strip().lower()
    if channel in _CHANNELS:
        return {"channel": channel}
    if detect.is_macos():
        for path in _MAC_BINARIES.values():
            if Path(path).exists():
                return {"executable_path": path}
        return {}
    for name in _BINARIES:
        found = shutil.which(name)
        if found:
            return {"executable_path": found}
    return {}  # Playwright's own Chromium


class _Worker:
    """Owns Playwright and the persistent browser context on one thread."""

    def __init__(self) -> None:
        self._jobs: queue.Queue = queue.Queue()
        self._ctx: Any = None
        self._devtools = False
        threading.Thread(target=self._loop, name="ultron-browser", daemon=True).start()

    def call(self, fn: Callable[[Any], Any], timeout: float = 60) -> Any:
        done: queue.Queue = queue.Queue(maxsize=1)
        self._jobs.put((fn, done))
        ok, value = done.get(timeout=timeout)
        if not ok:
            raise value
        return value

    def _page(self, devtools: bool = False) -> Any:
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise UnsupportedFeature(
                "browser.playwright",
                "Playwright isn't installed",
                "uv pip install 'ultron-unix[browser]' then 'playwright install chromium'",
            ) from exc

        visible = detect.has_display()
        alive = False
        if self._ctx is not None:
            try:
                alive = bool(self._ctx.pages) or self._ctx.new_page() is not None
            except Exception:
                alive = False
        if not alive or (devtools and not self._devtools):
            if self._ctx is not None:
                try:
                    self._ctx.close()
                except Exception:
                    pass
            if not hasattr(self, "_pw"):
                self._pw = sync_playwright().start()
            PROFILE_DIR.mkdir(parents=True, exist_ok=True)
            args = ["--start-maximized", "--hide-crash-restore-bubble"]
            if devtools:
                args.append("--auto-open-devtools-for-tabs")
            self._ctx = self._pw.chromium.launch_persistent_context(
                str(PROFILE_DIR),
                **_browser_binary(),
                headless=not visible,
                no_viewport=visible or None,
                # Keep the browser's sandbox ON (Playwright disables it by default):
                # this browser visits untrusted pages.
                chromium_sandbox=True,
                args=args,
            )
            self._devtools = devtools
            # One clean tab: drop tabs restored from the last session so Ultron
            # never acts on a tab the user can't see.
            for extra in self._ctx.pages[1:]:
                extra.close()
            self._active = self._ctx.pages[0] if self._ctx.pages else self._ctx.new_page()
            # Links that open a new tab become the tab Ultron works on.
            self._ctx.on("page", lambda page: setattr(self, "_active", page))
        active = getattr(self, "_active", None)
        if active is None or active.is_closed():
            pages = self._ctx.pages
            active = self._active = pages[-1] if pages else self._ctx.new_page()
        return active

    def _loop(self) -> None:
        while True:
            fn, done = self._jobs.get()
            try:
                done.put((True, fn(self)))
            except Exception as exc:  # report back, keep the worker alive
                done.put((False, exc))


_worker: _Worker | None = None
_wlock = threading.Lock()
_last_f12 = 0.0


def _call(fn: Callable[[_Worker], Any], timeout: float = 60) -> Any:
    """Run a job on the browser thread; a missing browser becomes a spoken sentence."""
    try:
        return _w().call(fn, timeout=timeout)
    except UnsupportedFeature as exc:
        return f"I can't drive a browser on this machine: {exc}"
    except PlatformError as exc:
        return f"The browser didn't start: {exc}"


def _w() -> _Worker:
    global _worker
    with _wlock:
        if _worker is None:
            _worker = _Worker()
        return _worker


def _window_id() -> str | None:
    """Window id of Ultron's own browser: the process using PROFILE_DIR."""
    import psutil

    from ultron_unix import windows

    profile = str(PROFILE_DIR).lower()
    pids = set()
    for process in psutil.process_iter(["name", "cmdline"]):
        try:
            name = (process.info["name"] or "").lower()
            if not any(browser in name for browser in ("chrome", "chromium", "brave", "edge")):
                continue
            if profile in " ".join(process.info["cmdline"] or []).lower():
                pids.add(process.pid)
        except psutil.Error:
            continue
    if not pids:
        return None
    try:
        found = [window for window in windows.list_windows() if window.pid in pids]
    except Exception:  # noqa: BLE001 - no window backend on this session
        return None
    return found[0].id if found else None


def _confirm_devtools_prompt() -> None:
    """Chromium may ask "Open DevTools?" the first time in a profile.

    The user asked Ultron to press F12, so answer the browser's own prompt for
    them: tick the remember box and click Open DevTools, using the same element
    list and real clicks as desktop_control. Only that exact prompt.
    """
    import time

    from ultron_unix import elements, windows
    from ultron_unix.compat import desktop_control

    for _ in range(6):  # the prompt takes a moment to appear
        time.sleep(0.2)
        front = windows.active()
        if front is None:
            continue
        tree = elements.list(front)
        by_name = {element.name.lower(): element for element in tree}
        if "open devtools" not in by_name:
            continue
        if "remember my decision" in by_name:
            box = by_name["remember my decision"]
            desktop_control.click_at(box.x, box.y)
            time.sleep(0.15)
        desktop_control.click_at(by_name["open devtools"].x, by_name["open devtools"].y)
        return


def _named_by_user(host: str, said: str) -> bool:
    base = host.lower().removeprefix("www.")
    return bool(base) and (base in said.lower() or base.split(".")[0] in said.lower())


def _locate(page: Any, text: str) -> Any:
    pattern = re.compile(re.escape(text), re.I)
    for locator in (
        page.get_by_role("button", name=pattern),
        page.get_by_role("link", name=pattern),
        page.get_by_role("menuitem", name=pattern),
        page.get_by_role("tab", name=pattern),
        page.get_by_text(pattern),
    ):
        if locator.count():
            return locator.first
    return None


# -- tools --------------------------------------------------------------------------


def run(name: str, args: dict[str, Any], said: str) -> Any:
    if name == "browser_open":
        raw = str(args.get("url", "")).strip()[:500]
        url = raw if raw.startswith(("http://", "https://")) else f"https://{raw}"
        host = urlparse(url).hostname or ""
        if urlparse(url).scheme not in ("http", "https") or not _HOST.fullmatch(host):
            return "That isn't a web address I can open."
        if not _named_by_user(host, said):
            return {
                "confirm": f"I'd like to open {host} in the Ultron browser. Say yes to open "
                "it, or cancel.",
                "action": "browser_goto",
                "args": {"url": url},
            }
        return execute("browser_goto", {"url": url})

    if name == "browser_read":

        def read(worker: _Worker) -> dict[str, Any]:
            page = worker._page()
            text = (
                page.inner_text("body", timeout=10000) if page.url != "about:blank" else ""
            )
            clickable = page.eval_on_selector_all(
                "a, button, [role=button], input[type=submit]",
                "els => els.filter(e => e.offsetParent !== null)"
                ".map(e => (e.innerText || e.value || e.getAttribute('aria-label') || '').trim())"
                ".filter(t => t && t.length < 60).slice(0, 40)",
            )
            return {
                "title": page.title(),
                "url": page.url,
                "text": re.sub(r"\s+", " ", text).strip()[:3000],
                "clickable": list(dict.fromkeys(clickable)),
            }

        page = _call(read)
        return page if isinstance(page, str) else {"page": page}

    if name == "browser_click":
        target = str(args.get("text", "")).strip()[:100]
        if not target:
            return "What should I click?"
        if _RISKY_CLICK.search(target):
            return {
                "confirm": f"I'm about to click “{target}” in the Ultron browser. That may "
                "buy, send, submit or change something. Say yes to click it, or cancel.",
                "action": "browser_click",
                "args": {"text": target},
            }
        return execute("browser_click", {"text": target})

    if name == "browser_type":
        field = str(args.get("field", "")).strip()[:100]
        text = str(args.get("text", ""))[:2000]
        if re.search(r"pass(word|code)|\bpin\b|otp|cvv|card number", field, re.I):
            return (
                "I don't type passwords, PINs, codes or card numbers. Please type that "
                "yourself in the Ultron browser."
            )

        def type_(worker: _Worker) -> str:
            page = worker._page()
            pattern = re.compile(re.escape(field), re.I)
            locator = None
            for candidate in (
                page.get_by_label(pattern),
                page.get_by_placeholder(pattern),
                page.get_by_role("textbox", name=pattern),
                page.get_by_role("searchbox", name=pattern),
                page.get_by_role("combobox", name=pattern),
            ):
                if candidate.count():
                    locator = candidate.first
                    break
            if locator is None:
                return f"I couldn't find a field called {field} on this page."
            if (locator.get_attribute("type") or "").lower() == "password" or re.search(
                r"pass(word|code)|\bpin\b|otp|cvv", field, re.I
            ):
                return (
                    "I don't type passwords, PINs or codes. Please type that one yourself "
                    "in the Ultron browser."
                )
            locator.fill(text)
            if args.get("press_enter"):
                locator.press("Enter")
            return f"Typed into {field}."

        return _call(type_)

    if name == "browser_key":
        key = str(args.get("key", "")).strip().lower().replace(" ", "")
        if key == "f12":
            return execute("browser_devtools", {})
        if key not in _KEYS:
            return f"I can press {', '.join(sorted(_KEYS))}."
        canon = {
            "pagedown": "PageDown",
            "pageup": "PageUp",
            "arrowdown": "ArrowDown",
            "arrowup": "ArrowUp",
            "arrowleft": "ArrowLeft",
            "arrowright": "ArrowRight",
        }.get(key, key.capitalize())
        def press_key(worker: _Worker) -> str:
            worker._page().keyboard.press(canon)
            return f"Pressed {canon}."

        return _call(press_key)

    if name == "browser_devtools":
        return execute("browser_devtools", {})

    return f"Unknown browser tool {name}"


def execute(action: str, args: dict[str, Any]) -> str:
    if action == "browser_goto":

        def go(worker: _Worker) -> str:
            page = worker._page()
            page.goto(args["url"], wait_until="domcontentloaded", timeout=30000)
            page.bring_to_front()
            return f"Opened {page.title() or urlparse(args['url']).hostname} in the Ultron browser."

        return _call(go)

    if action == "browser_click":

        def click(worker: _Worker) -> str:
            page = worker._page()
            locator = _locate(page, args["text"])
            if locator is None:
                return f"I couldn't find “{args['text']}” on this page."
            locator.click(timeout=10000)
            page.wait_for_load_state("domcontentloaded", timeout=15000)
            return f"Clicked “{args['text']}”. Now on: {page.title()}."

        return _call(click)

    if action == "browser_devtools":
        import time

        # F12 toggles: if the model fires two F12-ish tools in one go, the
        # second would close DevTools again. Ignore repeats within 3 s.
        global _last_f12
        if time.monotonic() - _last_f12 < 3:
            return "Developer tools are already open in the Ultron browser."
        _last_f12 = time.monotonic()
        from ultron.server.ultron_brain import desktop_control_enabled

        if desktop_control_enabled() and detect.has_display():
            # Real F12: bring the window to the front and press the key at the OS
            # level (instant, keeps the page and its state).
            from ultron_unix import windows
            from ultron_unix.compat import desktop_control

            _call(lambda worker: worker._page().bring_to_front())
            window_id = _window_id()
            if window_id and desktop_control.focus(window_id):
                desktop_control.press("f12")
                _confirm_devtools_prompt()
                return "Pressed F12: developer tools toggled in the Ultron browser."
            if windows.active() is not None:  # no window matched: try the front one
                desktop_control.press("f12")
                _confirm_devtools_prompt()
                return "Pressed F12: developer tools toggled in the Ultron browser."
        # Desktop control off (ULTRON_DISABLE_DESKTOP_CONTROL), headless, or the
        # desktop refused focus: relaunch with DevTools on through Playwright,
        # open tabs restored. No OS-level input on this path.

        def dev(worker: _Worker) -> str:
            open_urls: list[str] = []
            active_idx = 0
            was_devtools_alive = False
            if worker._ctx is not None:
                try:
                    live_pages = [page for page in worker._ctx.pages if not page.is_closed()]
                    open_urls = [page.url for page in live_pages]
                    active = getattr(worker, "_active", None)
                    if active in live_pages:
                        active_idx = live_pages.index(active)
                    was_devtools_alive = bool(getattr(worker, "_devtools", False) and live_pages)
                except Exception:
                    open_urls = []

            first_page = worker._page(devtools=True)
            if was_devtools_alive:
                first_page.bring_to_front()
                return "Developer tools are open in the Ultron browser."

            restored = [first_page]
            if open_urls:
                if open_urls[0] and open_urls[0] != "about:blank":
                    first_page.goto(open_urls[0], wait_until="domcontentloaded", timeout=30000)
                for tab_url in open_urls[1:]:
                    tab = worker._ctx.new_page()
                    if tab_url and tab_url != "about:blank":
                        tab.goto(tab_url, wait_until="domcontentloaded", timeout=30000)
                    restored.append(tab)
                target = restored[active_idx] if active_idx < len(restored) else restored[0]
                worker._active = target
                target.bring_to_front()
            return "Developer tools are open in the Ultron browser."

        return _call(dev, timeout=90)

    return f"Unknown browser action {action}"
