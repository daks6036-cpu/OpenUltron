"""The window-manager contract: list, focus, close."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Window:
    """One top-level window Ultron can see."""

    id: str
    title: str = ""
    app: str = ""
    pid: int | None = None
    rect: tuple[int, int, int, int] | None = None  # x, y, width, height
    workspace: int | None = None
    focused: bool = False
    backend: str = ""

    @property
    def width(self) -> int:
        return self.rect[2] if self.rect else 0

    @property
    def height(self) -> int:
        return self.rect[3] if self.rect else 0

    def matches(self, needle: str) -> bool:
        needle = needle.strip().lower()
        return bool(needle) and (needle in self.title.lower() or needle in self.app.lower())


class WindowBackend(ABC):
    """What a desktop/window-manager backend has to implement."""

    name = "abstract"

    @abstractmethod
    def list(self) -> list[Window]:
        """Every normal top-level window, front-most first."""

    @abstractmethod
    def focus(self, window: Window) -> bool:
        """Raise and activate *window*."""

    def close(self, window: Window) -> bool:
        """Ask the app to close the window (WM_DELETE, not SIGKILL)."""
        return False

    def focus_app(self, app: str) -> bool:
        """Bring the app's first window forward by app name."""
        for window in self.list():
            if app.lower() in window.app.lower() or app.lower() in window.title.lower():
                return self.focus(window)
        return False

    def bounds(self, window: Window) -> tuple[int, int, int, int] | None:
        return window.rect


@dataclass
class RecordingWindows(WindowBackend):
    """Test double: serve a fixed window list and record focus/close calls."""

    windows: list[Window] = field(default_factory=list)
    focused: list[str] = field(default_factory=list)
    closed: list[str] = field(default_factory=list)
    name: str = "recording"

    def list(self) -> list[Window]:
        return list(self.windows)

    def focus(self, window: Window) -> bool:
        self.focused.append(window.id)
        return True

    def close(self, window: Window) -> bool:
        self.closed.append(window.id)
        return True
