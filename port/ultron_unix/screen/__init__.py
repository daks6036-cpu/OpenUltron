"""Screen reading: capture plus on-device OCR."""

from __future__ import annotations

from ultron_unix.screen.capture import (
    Shot,
    display_size,
    grab,
    grab_shot,
    save,
    to_image,
)
from ultron_unix.screen.read_text import (
    asks_for_secret,
    find,
    languages,
    ocr,
    text_of,
)
from ultron_unix.screen.read_text import available as ocr_available

__all__ = [
    "Shot",
    "asks_for_secret",
    "display_size",
    "find",
    "grab",
    "grab_shot",
    "languages",
    "ocr",
    "ocr_available",
    "save",
    "text_of",
    "to_image",
]
