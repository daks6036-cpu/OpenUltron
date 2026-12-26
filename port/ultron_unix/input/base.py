"""The pointer and keyboard contract every backend implements."""

from __future__ import annotations

from abc import ABC, abstractmethod

from ultron_unix.errors import UnsupportedFeature


class InputBackend(ABC):
    """Mouse and keyboard, expressed the way Ultron's Pilot talks about them."""

    name = "abstract"

    @abstractmethod
    def position(self) -> tuple[int, int]:
        """Current pointer coordinates."""

    @abstractmethod
    def move(self, x: int, y: int) -> None:
        """Warp the pointer to (x, y)."""

    @abstractmethod
    def click(
        self,
        x: int | None = None,
        y: int | None = None,
        *,
        button: str = "left",
        double: bool = False,
    ) -> None:
        """Click once (or twice) at (x, y), or wherever the pointer is."""

    @abstractmethod
    def scroll(self, steps: int, *, x: int | None = None, y: int | None = None) -> None:
        """Scroll at the pointer; positive scrolls down."""

    def scroll_horizontal(
        self, steps: int, *, x: int | None = None, y: int | None = None
    ) -> None:
        """Scroll sideways: positive steps go right. Backends without a sideways
        wheel say so instead of scrolling the wrong way."""
        raise UnsupportedFeature(
            "input.scroll_horizontal",
            f"the {self.name} backend has no horizontal wheel",
            "scroll with the keyboard (arrow keys) or use the vertical wheel",
        )

    @abstractmethod
    def drag(self, start: tuple[int, int], end: tuple[int, int]) -> None:
        """Press at *start*, glide to *end*, release."""

    @abstractmethod
    def press(self, combo: str) -> None:
        """Press a chord such as 'ctrl+s' or 'cmd+shift+4'."""

    @abstractmethod
    def type_text(self, text: str) -> None:
        """Type *text* into the focused window."""

    def key_down(self, key: str) -> bool | None:
        """Whether *key* is held right now; None when the backend cannot tell."""
        return None

    def supports_absolute_pointer(self) -> bool:
        """False on Wayland, where the pointer cannot be warped to a point."""
        return True


class RecordingBackend(InputBackend):
    """In-memory backend: records calls instead of touching a real desktop."""

    name = "recording"

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple, dict]] = []
        self._pos = (0, 0)

    def _record(self, action: str, *args, **kwargs) -> None:
        self.calls.append((action, args, kwargs))

    def position(self) -> tuple[int, int]:
        return self._pos

    def move(self, x: int, y: int) -> None:
        self._record("move", x, y)
        self._pos = (x, y)

    def click(self, x=None, y=None, *, button="left", double=False) -> None:
        self._record("click", x, y, button=button, double=double)
        if x is not None and y is not None:
            self._pos = (x, y)

    def scroll(self, steps: int, *, x=None, y=None) -> None:
        self._record("scroll", steps, x=x, y=y)

    def drag(self, start, end) -> None:
        self._record("drag", start, end)
        self._pos = end

    def press(self, combo: str) -> None:
        self._record("press", combo)

    def type_text(self, text: str) -> None:
        self._record("type_text", text)

    def key_down(self, key: str) -> bool | None:
        """Whether *key* is held right now; None when the backend cannot tell."""
        return None

    def supports_absolute_pointer(self) -> bool:
        return True
