"""Find words on a screenshot with on-device OCR.

Drop-in for ``ultron.server.screen_text``: same ``ocr()``, ``find()`` and
``asks_for_secret()``, backed by tesseract instead of Windows' OcrEngine.
"""

from __future__ import annotations

from typing import Any

from ultron_unix.screen.read_text import asks_for_secret, find, text_of
from ultron_unix.screen.read_text import ocr as _ocr

__all__ = ["asks_for_secret", "find", "ocr", "text_of"]


def ocr(img: Any, scale: int = 2) -> list[list[list]] | None:
    """Lines of [word, x, y, width, height] in *img* pixels; None if OCR can't run."""
    return _ocr(img, scale)
