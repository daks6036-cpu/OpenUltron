"""Screenshot capture: mss/Pillow when present, the desktop's own tool otherwise.

Upstream took screenshots with Windows GDI and read them with Windows' OCR.
The port keeps the same shape — a Pillow image, region-croppable — but sources
it from whatever the session provides, so it works on X11, Wayland and macOS
with zero mandatory dependencies.
"""

from __future__ import annotations

import io
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ultron_unix import detect, shell
from ultron_unix.errors import UnsupportedFeature

# (command, argv-builder) for sessions without mss/Pillow.
_COMMANDS: dict[str, list[list[str]]] = {
    "wayland": [
        ["grim", "-t", "png", "{path}"],
        ["gnome-screenshot", "-f", "{path}"],
        ["spectacle", "-b", "-n", "-o", "{path}"],
    ],
    "x11": [
        ["gnome-screenshot", "-f", "{path}"],
        ["scrot", "-o", "{path}"],
        ["import", "-window", "root", "{path}"],
        ["spectacle", "-b", "-n", "-o", "{path}"],
    ],
    "darwin": [["screencapture", "-x", "{path}"]],
}


@dataclass(frozen=True)
class Shot:
    """A screenshot as PNG bytes plus its pixel size."""

    data: bytes
    width: int
    height: int

    def image(self) -> Any:
        """Decode to a Pillow image (raises when Pillow is missing)."""
        return to_image(self)


def _pillow() -> Any:
    try:
        from PIL import Image
    except ImportError as exc:  # pragma: no cover - pillow is an extra
        raise UnsupportedFeature(
            "screen.capture", "needs Pillow: uv pip install 'ultron-unix[screen]'"
        ) from exc
    return Image


def grab(monitor: int = 0, bbox: tuple[int, int, int, int] | None = None) -> Any:
    """Capture a screen region as a Pillow image.

    *monitor* 0 is the whole virtual desktop; *bbox* is (left, top, width, height).
    """
    shot = grab_shot(monitor=monitor, bbox=bbox)
    return to_image(shot)


def grab_shot(monitor: int = 0, bbox: tuple[int, int, int, int] | None = None) -> Shot:
    """Capture without requiring Pillow (returns the PNG bytes)."""
    if bbox is None:
        shot = _via_mss(monitor)
        if shot is not None:
            return shot
    return _via_command(bbox)


def _via_mss(monitor: int) -> Shot | None:
    try:
        import mss  # type: ignore[import-not-found]
    except ImportError:
        return None
    try:
        with mss.mss() as grabber:
            monitors = grabber.monitors or []
            index = monitor if 0 <= monitor < len(monitors) else 0
            if not monitors:
                return None
            raw = grabber.grab(monitors[index])
            png = mss.tools.to_png(raw.rgb, raw.size)
            return Shot(png, raw.width, raw.height)
    except Exception:  # mss fails without a display, on some Wayland setups, etc.
        return None


def _via_command(bbox: tuple[int, int, int, int] | None) -> Shot:
    kind = detect.session()
    builders = _COMMANDS.get(kind, [])
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "screen.png"
        for argv_template in builders:
            if not shell.has(argv_template[0]):
                continue
            argv = [part.replace("{path}", str(path)) for part in argv_template]
            if bbox and argv[0] == "screencapture":
                left, top, width, height = bbox
                argv = ["screencapture", "-x", "-R", f"{left},{top},{width},{height}", str(path)]
            result = shell.run(argv, timeout=30)
            if not result.ok or not path.exists():
                continue
            shot = Shot(path.read_bytes(), 0, 0)
            sized = _with_size(shot)
            if bbox:
                sized = _crop(sized, bbox)
            return sized
    raise UnsupportedFeature(
        "screen.capture",
        "no capture tool found: install mss (uv pip install 'ultron-unix[screen]'), "
        + "grim (Wayland), scrot (X11) or use macOS's built-in screencapture",
    )


def _with_size(shot: Shot) -> Shot:
    if shot.width and shot.height:
        return shot
    try:
        from PIL import Image
    except ImportError:
        return shot
    with Image.open(io.BytesIO(shot.data)) as image:
        return Shot(shot.data, image.width, image.height)


def _crop(shot: Shot, bbox: tuple[int, int, int, int]) -> Shot:
    try:
        from PIL import Image
    except ImportError:
        return shot
    left, top, width, height = bbox
    with Image.open(io.BytesIO(shot.data)) as image:
        cropped = image.crop((left, top, left + width, top + height))
        buffer = io.BytesIO()
        cropped.save(buffer, format="PNG")
        return Shot(buffer.getvalue(), cropped.width, cropped.height)


def to_image(shot: Shot) -> Any:
    """Decode a Shot to a Pillow image."""
    Image = _pillow()
    image = Image.open(io.BytesIO(shot.data))
    image.load()
    return image


def display_size() -> tuple[int, int]:
    """Total pixel size of the virtual desktop."""
    try:
        import mss  # type: ignore[import-not-found]

        with mss.mss() as grabber:
            monitors = grabber.monitors or []
            if monitors:
                return int(monitors[0]["width"]), int(monitors[0]["height"])
    except Exception:
        pass
    if detect.is_macos() and shell.has("system_profiler"):
        result = shell.run(["system_profiler", "-json", "SPDisplaysDataType"], timeout=20)
        if result.ok:
            import json

            try:
                data = json.loads(result.out)
                for gpu in data.get("SPDisplaysDataType", []):
                    for item in gpu.get("spdisplays_ndrvs", []):
                        resolution = item.get("_spdisplays_resolution") or item.get(
                            "spdisplays_resolution"
                        )
                        if resolution and "x" in resolution:
                            width, _, rest = resolution.partition("x")
                            return int("".join(ch for ch in width if ch.isdigit())), int(
                                "".join(ch for ch in rest.split()[0] if ch.isdigit())
                            )
            except (ValueError, KeyError, TypeError):
                pass
    if shell.has("xrandr"):
        result = shell.run(["xrandr", "--current"], timeout=5)
        width = height = 0
        for line in result.lines():
            if " connected" in line and "+" in line:
                for token in line.split():
                    if token[0].isdigit() and "x" in token:
                        size = token.split("+")[0]
                        left, _, right = size.partition("x")
                        if left.isdigit() and right.isdigit():
                            width, height = max(width, int(left)), max(height, int(right))
        if width and height:
            return width, height
    raise UnsupportedFeature(
        "screen.capture", "cannot determine display size without mss, xrandr or system_profiler"
    )


def save(shot: Shot, path: str | Path) -> Path:
    target = Path(path).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(shot.data)
    return target


def env_has_display() -> bool:
    return detect.session() != detect.HEADLESS or bool(os.environ.get("DISPLAY"))
