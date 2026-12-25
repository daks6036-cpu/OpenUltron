"""Window management on macOS through System Events (AppleScript)."""

from __future__ import annotations

from ultron_unix import quartz, shell
from ultron_unix.windows.base import Window, WindowBackend


def _osascript(script: str, timeout: float = 10.0):  # noqa: ANN202
    return shell.run(["osascript", "-e", script], timeout=timeout)


def _escape(name: str) -> str:
    return name.replace("\\", "\\\\").replace('"', '\\"')


class MacWindows(WindowBackend):
    name = "quartz"

    def list(self) -> list[Window]:
        script = (
            'tell application "System Events" to get name of every process '
            "whose background only is false"
        )
        result = _osascript(script)
        if not result.ok:
            return []
        names = [part.strip() for part in result.out.strip().split(",") if part.strip()]
        front = self.foreground_name()
        windows: list[Window] = []
        for name in names:
            rect = self._bounds(name)
            windows.append(
                Window(
                    id=name,
                    title=name,
                    app=name,
                    rect=rect,
                    focused=(name == front),
                    backend="macos",
                )
            )
        windows.sort(key=lambda window: not window.focused)
        return windows

    def foreground_name(self) -> str:
        result = _osascript(
            'tell application "System Events" to get name of first process whose frontmost is true'
        )
        return result.out.strip() if result.ok else ""

    def _bounds(self, app: str) -> tuple[int, int, int, int] | None:
        result = _osascript(
            f'tell application "System Events" to tell process "{_escape(app)}" '
            "to get {position, size} of window 1",
            timeout=5,
        )
        if not result.ok:
            return None
        numbers = [
            int(chunk)
            for chunk in result.out.replace(",", " ").split()
            if chunk.lstrip("-").isdigit()
        ]
        if len(numbers) != 4:
            return None
        return numbers[0], numbers[1], numbers[2], numbers[3]

    def focus(self, window: Window) -> bool:
        app = _escape(window.app or window.title)
        result = _osascript(f'tell application "{app}" to activate', timeout=10)
        if result.ok:
            return True
        # An app that does not answer activate() directly can still be raised
        # through System Events, which needs the Accessibility permission.
        return _osascript(
            f'tell application "System Events" to set frontmost of process "{app}" to true',
            timeout=10,
        ).ok

    def close(self, window: Window) -> bool:
        app = _escape(window.app or window.title)
        return _osascript(
            f'tell application "System Events" to tell process "{app}" '
            "to click button 1 of window 1",
            timeout=10,
        ).ok

    def trusted(self) -> bool:
        return quartz.trusted()
