"""The element layer: AT-SPI when it is there, OCR when it is not.

pyatspi is replaced by a tiny fake that speaks the same calls, so the tree walk
is tested here without a desktop session.
"""

from __future__ import annotations

import sys
import types

import pytest

from ultron_unix import detect, elements
from ultron_unix.elements import Element, OcrElements, RecordingElements
from ultron_unix.elements.atspi import AtspiElements, _element, _walk
from ultron_unix.windows.base import Window

WINDOW = Window(id="0x1", title="Files", app="nautilus", rect=(100, 200, 800, 600))


class FakeRect:
    def __init__(self, x: int, y: int, width: int, height: int) -> None:
        self.x, self.y, self.width, self.height = x, y, width, height


class FakeState:
    def __init__(self, focused: bool) -> None:
        self.focused = focused

    def contains(self, flag: int) -> bool:
        return self.focused and flag == 1


class FakeComponent:
    def __init__(self, rect: FakeRect) -> None:
        self._rect = rect

    def getExtents(self, coords: int):  # noqa: N802 - pyatspi names
        assert coords == "desktop"
        return self._rect


class FakeAccessible:
    """One node: role, name, rectangle, children."""

    def __init__(
        self,
        name: str = "",
        role: str = "panel",
        rect: tuple[int, int, int, int] | None = None,
        children: list[FakeAccessible] | None = None,
        focused: bool = False,
    ) -> None:
        self.name = name
        self.role = role
        self.rect = rect
        self.children = children or []
        self.childCount = len(self.children)
        self.state = FakeState(focused)

    def getChildAtIndex(self, index: int):  # noqa: N802
        return self.children[index]

    def getRoleName(self) -> str:  # noqa: N802
        return self.role

    def queryComponent(self):  # noqa: N802
        if self.rect is None:
            raise LookupError("no component interface")
        return FakeComponent(FakeRect(*self.rect))


@pytest.fixture(autouse=True)
def display(monkeypatch):
    """Every test here runs as if there were a display to read."""
    monkeypatch.setattr(detect, "has_display", lambda: True)


@pytest.fixture
def atspi(monkeypatch):
    """A fake pyatspi whose desktop holds one application, 'nautilus'."""

    def install(root: FakeAccessible, desktop_coords: str = "desktop") -> None:
        module = types.SimpleNamespace(
            Registry=types.SimpleNamespace(getDesktop=lambda index: root),
            DESKTOP_COORDS=desktop_coords,
            STATE_FOCUSED=1,
        )
        monkeypatch.setitem(sys.modules, "pyatspi", module)
        return module

    return install


def test_atspi_maps_roles_names_and_rectangles(atspi):
    app = FakeAccessible("nautilus", "application", children=[
        FakeAccessible("Files", "frame", rect=(100, 200, 800, 600), children=[
            FakeAccessible("Home", "push button", rect=(110, 210, 80, 30)),
            FakeAccessible("Search", "entry", rect=(300, 210, 200, 30), focused=True),
            FakeAccessible("", "filler", rect=(0, 0, 10, 10)),
            FakeAccessible("Secret", "password text", rect=(400, 400, 200, 30)),
        ]),
    ])
    atspi(FakeAccessible(children=[app]))

    found = AtspiElements().list(WINDOW)

    assert [(element.name, element.role) for element in found] == [
        ("Home", "Button"),
        ("Search", "Entry"),
        ("Secret", "TextField"),
    ]
    home = found[0]
    # the centre of the control, in screen coordinates
    assert (home.x, home.y) == (150, 225)
    assert found[1].focused is True
    assert found[2].password is True


def test_atspi_matches_a_window_by_its_title_when_the_app_name_differs(atspi):
    other = FakeAccessible("something", "application")
    app = FakeAccessible("nautilus", "application", children=[FakeAccessible("Files", "frame")])
    fake = atspi(FakeAccessible(children=[other, app]))

    assert AtspiElements()._application(WINDOW) is app
    assert AtspiElements().available() is True
    assert fake.DESKTOP_COORDS == "desktop"


def test_atspi_is_unavailable_without_pyatspi(monkeypatch):
    monkeypatch.setitem(sys.modules, "pyatspi", None)
    assert AtspiElements().available() is False
    with pytest.raises(Exception):
        AtspiElements().list(WINDOW)


def test_walk_visits_parents_before_children():
    leaf = FakeAccessible("leaf", rect=(0, 0, 5, 5))
    middle = FakeAccessible("middle", children=[leaf])
    root = FakeAccessible("root", children=[middle])

    assert [node.name for node in _walk(root, None)] == ["root", "middle", "leaf"]


def test_element_ignores_nodes_without_a_rectangle():
    assert _element(FakeAccessible("x", "push button"), None) is None
    # a zero-size control is not clickable either
    assert _element(FakeAccessible("x", "push button", rect=(0, 0, 0, 0)), None) is None


def test_ocr_elements_turn_lines_into_targets(monkeypatch):
    from ultron_unix.screen import capture, read_text

    monkeypatch.setattr(capture, "grab", lambda bbox=None: f"shot{bbox}")
    monkeypatch.setattr(
        read_text,
        "ocr",
        lambda img, scale=2: [
            [["Save", 10, 20, 40, 12], ["as", 55, 20, 12, 12]],
            [["Password", 10, 60, 60, 12]],
        ],
    )
    monkeypatch.setattr(read_text, "asks_for_secret", lambda lines: "Password" in lines[0][0][0])

    found = OcrElements().list(WINDOW)

    assert [(element.name, element.x, element.y) for element in found] == [
        ("Save as", 138, 226),
        ("Password", 140, 266),
    ]
    assert found[1].password is True
    assert not found[0].password


def test_ocr_elements_need_a_rectangle(monkeypatch):
    from ultron_unix.screen import capture

    monkeypatch.setattr(capture, "grab", lambda bbox=None: pytest.fail("nothing to capture"))
    assert OcrElements().list(Window(id="0x1", title="x")) == []


def test_env_override_picks_the_recording_backend(monkeypatch):
    monkeypatch.setenv("ULTRON_UNIX_ELEMENTS", "recording")
    elements.reset()
    try:
        assert isinstance(elements.backend(), RecordingElements)
    finally:
        elements.reset()
        monkeypatch.delenv("ULTRON_UNIX_ELEMENTS")


def test_ocr_is_preferred_on_macos_and_without_a_display(monkeypatch):
    monkeypatch.setattr(detect, "is_macos", lambda: True)
    monkeypatch.setattr(detect, "has_display", lambda: True)
    elements.reset()
    try:
        assert isinstance(elements.backend(), OcrElements)
    finally:
        elements.reset()


def test_reading_a_window_without_a_display_explains_itself(monkeypatch):
    from ultron_unix.errors import UnsupportedFeature

    monkeypatch.setattr(detect, "has_display", lambda: False)
    with pytest.raises(UnsupportedFeature):
        elements.list(WINDOW)


def test_find_takes_an_exact_name_then_the_tightest_match(monkeypatch):
    source = RecordingElements(
        elements=[
            Element("All settings", "Button", 10, 10),
            Element("Settings", "Button", 20, 20),
        ]
    )
    monkeypatch.setattr(elements, "backend", lambda: source)
    assert elements.find(WINDOW, "Settings").x == 20
    assert elements.find(WINDOW, "sett").x == 20
    assert elements.find(WINDOW, "") is None


def test_a_failing_backend_reads_as_no_controls(monkeypatch):
    class Broken(RecordingElements):
        def list(self, window):  # noqa: A003 - matches the contract
            raise RuntimeError("the window closed")

    monkeypatch.setattr(elements, "backend", lambda: Broken())
    assert elements.list(WINDOW) == []
    assert elements.focused() is None
