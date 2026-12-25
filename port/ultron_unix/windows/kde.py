"""Window management on KDE Plasma through kdotool."""

from __future__ import annotations

from ultron_unix import shell
from ultron_unix.windows.base import Window, WindowBackend


class KdeWindows(WindowBackend):
    name = "kde"

    def list(self) -> list[Window]:
        if not shell.has("kdotool"):
            return []
        active = shell.run(["kdotool", "getactivewindow"], timeout=5)
        active_id = active.out.strip() if active.ok else ""
        result = shell.run(["kdotool", "search", "--class", ".*"], timeout=8)
        if not result.ok:
            result = shell.run(["kdotool", "search", "--name", ".*"], timeout=8)
        windows: list[Window] = []
        for win_id in result.lines():
            win_id = win_id.strip()
            if not win_id:
                continue
            name = shell.run(["kdotool", "getwindowname", win_id], timeout=5)
            geom = shell.run(["kdotool", "getwindowgeometry", "--shell", win_id], timeout=5)
            rect = None
            if geom.ok:
                values = {}
                for line in geom.lines():
                    if "=" in line:
                        key, _, value = line.partition("=")
                        values[key.strip()] = value.strip()
                try:
                    rect = (
                        int(values["X"]),
                        int(values["Y"]),
                        int(values["WIDTH"]),
                        int(values["HEIGHT"]),
                    )
                except (KeyError, ValueError):
                    rect = None
            windows.append(
                Window(
                    id=win_id,
                    title=name.out.strip() if name.ok else "",
                    rect=rect,
                    focused=(win_id == active_id),
                    backend="kde",
                )
            )
        return windows

    def focus(self, window: Window) -> bool:
        return shell.run(["kdotool", "windowactivate", window.id], timeout=5).ok

    def close(self, window: Window) -> bool:
        return shell.run(["kdotool", "windowclose", window.id], timeout=5).ok
