"""Read a window by looking at it: OCR the words and click the one asked for.

No accessibility tree is not the same as no way to work. Tesseract reads the
window's own pixels, so every label, button and link that is *written* in the
window becomes a target with a rectangle — the same shape of answer AT-SPI
gives, without needing the app to cooperate. Clicking by written name keeps
working on macOS (no AT-SPI there), in Java/SDL/Electron-in-a-video apps, and on
remote desktops.
"""

from __future__ import annotations

from ultron_unix import detect
from ultron_unix.elements.base import Element
from ultron_unix.screen import capture, read_text
from ultron_unix.windows import Window


class OcrElements:
    """Window text as a flat list of clickable lines, from a screenshot."""

    name = "ocr"

    def available(self) -> bool:
        return read_text.available() and detect.has_display()

    def list(self, window: Window) -> list[Element]:
        rect = window.rect
        if not rect or rect[2] <= 0 or rect[3] <= 0:
            return []
        left, top, width, height = rect
        img = capture.grab(bbox=(left, top, width, height))
        lines = read_text.ocr(img) or []
        out: list[Element] = []
        for words in lines:
            text = " ".join(str(word[0]) for word in words).strip()
            if not text:
                continue
            x0 = min(word[1] for word in words)
            x1 = max(word[1] + word[3] for word in words)
            y0 = min(word[2] for word in words)
            y1 = max(word[2] + word[4] for word in words)
            out.append(
                Element(
                    name=text[:120],
                    role="Text",
                    x=left + round((x0 + x1) / 2),
                    y=top + round((y0 + y1) / 2),
                    password=read_text.asks_for_secret([words]),
                    w=round(x1 - x0),
                    h=round(y1 - y0),
                )
            )
        return out
