"""The accessibility-tree contract: what is on screen, where, and is it secret.

Upstream read Windows UI Automation. Linux has the same idea in AT-SPI2, and
macOS in AXUIElement; both describe controls with a name, a role and a screen
rectangle, which is exactly what Pilot needs to click the right thing.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from ultron_unix.windows import Window

# The roles a screen reader can reach that are worth acting on. Mirrors
# upstream's _CLICKABLE, plus the AT-SPI spellings of the same controls.
CLICKABLE = frozenset(
    {
        "Button",
        "PushButton",
        "ToggleButton",
        "Link",
        "Hyperlink",
        "MenuItem",
        "Menu",
        "Tab",
        "PageTab",
        "ListItem",
        "CheckBox",
        "Check",
        "RadioButton",
        "Radio",
        "TreeItem",
        "TextField",
        "Entry",
        "Edit",
        "ComboBox",
        "SpinButton",
        "Slider",
        "Document",
        "DocumentFrame",
        "Text",
    }
)

# Text boxes take typing, not clicks: upstream's _TEXT_BOXES.
TEXT_ROLES = frozenset({"Edit", "Entry", "TextField", "Document", "ComboBox"})


@dataclass(frozen=True)
class Element:
    """One thing Ultron can aim at, in screen coordinates."""

    name: str
    role: str = "Text"
    x: int = 0  # centre, screen pixels
    y: int = 0
    password: bool = False
    w: int = 0
    h: int = 0
    focused: bool = False

    @property
    def clickable(self) -> bool:
        return self.role in CLICKABLE

    @property
    def text_box(self) -> bool:
        return self.role in TEXT_ROLES


class ElementsBackend(ABC):
    """What a platform has to provide to enumerate a window's controls."""

    name = "abstract"

    def available(self) -> bool:
        """Whether the tree can be read at all on this box."""
        return True

    @abstractmethod
    def list(self, window: Window) -> list[Element]:
        """The window's controls, in reading order."""

    def focused(self) -> Element | None:
        """The control that has keyboard focus, when the platform reports it."""
        return None


@dataclass
class RecordingElements(ElementsBackend):
    """Test double: serve a fixed control list, record what was asked for."""

    elements: list[Element] = field(default_factory=list)
    focus: Element | None = None
    windows: list[str] = field(default_factory=list)
    name: str = "recording"

    def list(self, window: Window) -> list[Element]:
        self.windows.append(window.id)
        return list(self.elements)

    def focused(self) -> Element | None:
        return self.focus
