"""Ultron's own browser: the gates, the profile, and the page work.

Playwright itself is not needed: a fake page answers the same calls, and the
worker's queue is bypassed, so nothing here opens a real browser.
"""

from __future__ import annotations

import pytest

from ultron_unix.compat import browser_control as bc


class FakeLocator:
    def __init__(self, name: str = "", count: int = 1) -> None:
        self.name = name
        self._count = count
        self.filled: list[str] = []
        self.pressed: list[str] = []
        self.clicked = 0

    @property
    def first(self) -> FakeLocator:
        return self

    def count(self) -> int:
        return self._count

    def get_attribute(self, name: str) -> str | None:
        return "password" if self.name == "password" else ""

    def fill(self, text: str) -> None:
        self.filled.append(text)

    def press(self, key: str) -> None:
        self.pressed.append(key)

    def click(self, timeout: int = 0) -> None:
        self.clicked += 1


class FakePage:
    def __init__(self, title: str = "Example", url: str = "https://example.com") -> None:
        self._title = title
        self.url = url
        self.visited: list[str] = []
        self.filled: list[tuple[str, str]] = []
        self.keys: list[str] = []
        self.front = 0
        self.found: dict[str, FakeLocator] = {}

    def title(self) -> str:
        return self._title

    def goto(self, url: str, **kwargs) -> None:
        self.visited.append(url)
        self.url = url
        self._title = "Example Domain"

    def bring_to_front(self) -> None:
        self.front += 1

    def inner_text(self, selector: str, timeout: int = 0) -> str:
        return "  Lots\n of\ttext  "

    def eval_on_selector_all(self, selector: str, script: str) -> list[str]:
        return ["Sign in", "Sign in", "Privacy"]

    def keyboard_press(self, key: str) -> None:
        self.keys.append(key)

    def get_by_role(self, role: str, name=None) -> FakeLocator:  # noqa: ANN001
        return FakeLocator(count=0)

    def get_by_text(self, pattern) -> FakeLocator:  # noqa: ANN001
        return self.found.get("text", FakeLocator(count=0))

    def get_by_label(self, pattern) -> FakeLocator:  # noqa: ANN001
        return self.found.get("label", FakeLocator(count=0))

    def get_by_placeholder(self, pattern) -> FakeLocator:  # noqa: ANN001
        return FakeLocator(count=0)

    def wait_for_load_state(self, state: str, timeout: int = 0) -> None:
        return None

    class keyboard:  # noqa: N801 - mirrors the Playwright attribute
        presses: list[str] = []

        @classmethod
        def press(cls, key: str) -> None:
            cls.presses.append(key)


class FakeWorker:
    """Stands in for the Playwright worker: one page, no browser."""

    def __init__(self, page: FakePage) -> None:
        self.page = page
        self._ctx = None
        self._devtools = False

    def _page(self, devtools: bool = False) -> FakePage:  # noqa: A003
        return self.page

    def call(self, fn, timeout: float = 60):  # noqa: ANN001
        return fn(self)


@pytest.fixture
def browser(monkeypatch):
    page = FakePage()
    worker = FakeWorker(page)
    monkeypatch.setattr(bc, "_w", lambda: worker)
    return page


def test_tools_match_upstream_names():
    assert bc.NAMES == {
        "browser_click",
        "browser_devtools",
        "browser_key",
        "browser_open",
        "browser_read",
        "browser_type",
    }
    assert len(bc.TOOLS) == 6


def test_profile_is_ultrons_own_directory():
    assert bc.PROFILE_DIR.name == "browser-profile"
    assert "ultron" in str(bc.PROFILE_DIR)


def test_opening_a_site_the_user_named_goes_straight_through(browser):
    assert bc.run("browser_open", {"url": "example.com"}, "open example.com") == (
        "Opened Example Domain in the Ultron browser."
    )
    assert browser.visited == ["https://example.com"]


def test_opening_a_site_the_user_did_not_name_asks_first(browser):
    answer = bc.run("browser_open", {"url": "https://example.com"}, "open my email")
    assert answer["action"] == "browser_goto"
    assert "example.com" in answer["confirm"]
    assert browser.visited == []


def test_a_bad_address_is_refused(browser):
    assert bc.run("browser_open", {"url": "not a url"}, "") == (
        "That isn't a web address I can open."
    )


def test_reading_a_page_is_marked_untrusted_and_tidy(browser):
    page = bc.run("browser_read", {}, "")["page"]
    assert page["title"] == "Example"
    assert page["text"] == "Lots of text"
    assert page["clickable"] == ["Sign in", "Privacy"]


def test_a_risky_click_is_only_prepared(browser):
    answer = bc.run("browser_click", {"text": "Buy now"}, "")
    assert answer["action"] == "browser_click"
    assert "buy" in answer["confirm"]
    assert bc.execute("browser_click", {"text": "Buy now"}).startswith("I couldn't find")


def test_clicking_a_link_works(browser):
    browser.found["text"] = FakeLocator("Sign in")
    assert bc.run("browser_click", {"text": "Sign in"}, "sign in") == (
        "Clicked “Sign in”. Now on: Example."
    )


def test_typing_into_a_field(browser):
    browser.found["label"] = FakeLocator("Search")
    assert bc.run(
        "browser_type", {"field": "Search", "text": "ultron", "press_enter": True}, ""
    ) == "Typed into Search."
    assert browser.found["label"].filled == ["ultron"]
    assert browser.found["label"].pressed == ["Enter"]


def test_passwords_are_never_typed(browser):
    assert "don't type passwords" in bc.run(
        "browser_type", {"field": "Password", "text": "x"}, ""
    )
    browser.found["label"] = FakeLocator("password")
    assert "don't type passwords" in bc.run(
        "browser_type", {"field": "Account", "text": "x"}, ""
    )
    assert browser.found["label"].filled == []


def test_a_missing_field_says_so(browser):
    assert bc.run("browser_type", {"field": "Search", "text": "x"}, "") == (
        "I couldn't find a field called Search on this page."
    )


def test_keys_are_sent_with_playwright_names(browser, monkeypatch):
    monkeypatch.setattr(FakePage, "keyboard", FakePage.keyboard, raising=False)
    FakePage.keyboard.presses.clear()
    assert bc.run("browser_key", {"key": "pagedown"}, "") == "Pressed PageDown."
    assert FakePage.keyboard.presses == ["PageDown"]


def test_only_known_keys_are_pressed(browser):
    assert bc.run("browser_key", {"key": "ctrl+shift+q"}, "").startswith("I can press")


def test_f12_means_devtools(browser, monkeypatch):
    seen: list[str] = []
    monkeypatch.setattr(bc, "execute", lambda action, args: seen.append(action) or "ok")
    assert bc.run("browser_key", {"key": "f12"}, "") == "ok"
    assert seen == ["browser_devtools"]


def test_devtools_repeats_are_ignored(browser, monkeypatch):
    import sys
    import types

    brain = types.ModuleType("ultron.server.ultron_brain")
    brain.desktop_control_enabled = lambda: False
    monkeypatch.setitem(sys.modules, "ultron.server.ultron_brain", brain)
    bc._last_f12 = 0.0
    first = bc.execute("browser_devtools", {})
    second = bc.execute("browser_devtools", {})
    assert first == "Developer tools are open in the Ultron browser."
    assert second == "Developer tools are already open in the Ultron browser."


def test_unknown_tool_and_action_say_so():
    assert bc.run("browser_teleport", {}, "") == "Unknown browser tool browser_teleport"
    assert bc.execute("teleport", {}) == "Unknown browser action teleport"


def test_the_browser_choice_follows_the_environment(monkeypatch):
    monkeypatch.setenv("ULTRON_BROWSER_BINARY", "/opt/my-chromium")
    assert bc._browser_binary() == {"executable_path": "/opt/my-chromium"}
    monkeypatch.delenv("ULTRON_BROWSER_BINARY")
    monkeypatch.setenv("ULTRON_BROWSER_CHANNEL", "msedge")
    assert bc._browser_binary() == {"channel": "msedge"}
    monkeypatch.setenv("ULTRON_BROWSER_CHANNEL", "nonsense")
    monkeypatch.setattr(bc.shutil, "which", lambda name: None)
    monkeypatch.setattr(bc.detect, "is_macos", lambda: False)
    assert bc._browser_binary() == {}, "falls back to Playwright's own Chromium"


def test_an_installed_browser_is_preferred_over_the_bundle(monkeypatch):
    monkeypatch.delenv("ULTRON_BROWSER_BINARY", raising=False)
    monkeypatch.delenv("ULTRON_BROWSER_CHANNEL", raising=False)
    monkeypatch.setattr(bc.detect, "is_macos", lambda: False)
    monkeypatch.setattr(
        bc.shutil, "which", lambda name: "/usr/bin/chromium" if name == "chromium" else None
    )
    assert bc._browser_binary() == {"executable_path": "/usr/bin/chromium"}


def test_a_missing_playwright_is_a_sentence_not_a_crash(monkeypatch):
    monkeypatch.setattr(bc, "_w", bc.__dict__["_w"])  # the real worker factory
    monkeypatch.setitem(__import__("sys").modules, "playwright", None)
    answer = bc.run("browser_read", {}, "")
    assert "can't drive a browser on this machine" in answer
    assert "playwright install chromium" in answer


def test_the_host_of_a_url_is_named_by_the_user():
    assert bc._named_by_user("www.github.com", "open github.com") is True
    assert bc._named_by_user("github.com", "open the page I had") is False
