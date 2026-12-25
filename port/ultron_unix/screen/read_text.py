"""On-device OCR with tesseract, and the word-matching logic Pilot needs.

Upstream called Windows' OcrEngine through PowerShell. The port uses tesseract
(``apt install tesseract-ocr`` / ``brew install tesseract``), which keeps the
same promise: the screenshot never leaves the machine.
"""

from __future__ import annotations

import csv
import io
import os
import re
import tempfile
from typing import Any

from ultron_unix import shell
from ultron_unix.errors import CommandMissing

# Words that describe the kind of thing, not what is written on it.
_KIND = re.compile(
    r"^(the|a|an) | (button|link|tab|menu|menu item|text|label|option|word|icon)$", re.I
)
# The words for it in the languages Ultron speaks; OCR may drop the cedilla.
_SECRET = re.compile(
    r"\b(password|passcode|pass code|pin|cvv|cvc|parola\w*|[sş]ifre\w*|senha)\b|पासवर्ड",
    re.I,
)

DEFAULT_LANGS = ("eng",)


def languages() -> str:
    """tesseract -l value from ULTRON_OCR_LANGS (default eng)."""
    raw = os.environ.get("ULTRON_OCR_LANGS", "").strip()
    return raw or "+".join(DEFAULT_LANGS)


def available() -> bool:
    return shell.has("tesseract")


def ocr(img: Any, scale: int = 2) -> list[list[list]] | None:
    """Lines of ``[word, x, y, width, height]`` in *img* pixels; None if OCR can't run.

    Mirrors ``ultron.server.screen_text.ocr`` so callers can swap modules.
    """
    if not available():
        return None
    scale = max(1, min(scale, 4))
    if scale != 1:
        img = img.resize((img.width * scale, img.height * scale))
    with tempfile.TemporaryDirectory() as tmp:
        png = os.path.join(tmp, "screen.png")
        tsv = os.path.join(tmp, "screen.tsv")
        img.save(png)
        result = shell.run(
            ["tesseract", png, os.path.join(tmp, "screen"), "-l", languages(), "--psm", "6", "tsv"],
            timeout=60,
        )
        if not result.ok:
            return None
        try:
            with open(tsv, encoding="utf-8", newline="") as handle:
                rows = list(csv.DictReader(handle, delimiter="\t", quoting=csv.QUOTE_NONE))
        except OSError:
            return None
    lines: dict[tuple[str, str, str], list[list[float | str]]] = {}
    for row in rows:
        text = (row.get("text") or "").strip()
        if not text:
            continue
        try:
            key = (row["block_num"], row["par_num"], row["line_num"])
            lines.setdefault(key, []).append(
                [
                    text,
                    int(row["left"]) / scale,
                    int(row["top"]) / scale,
                    int(row["width"]) / scale,
                    int(row["height"]) / scale,
                ]
            )
        except (KeyError, TypeError, ValueError):
            continue
    return list(lines.values())


def ocr_image_required(img: Any, scale: int = 2) -> list[list[list]]:
    """Like :func:`ocr`, but raises when tesseract is missing."""
    if not available():
        raise CommandMissing("tesseract", "install tesseract-ocr (apt) or tesseract (brew)")
    result = ocr(img, scale)
    return result if result is not None else []


def _plain(text: str) -> str:
    return re.sub(r"[^\w]+", " ", text).strip().casefold()


def find(lines: list[list[list]], target: str) -> list[tuple[int, int, str]]:
    """Every place the target's words are written: (x, y of the middle, whole line)."""
    want = target.strip().strip("\"'“”")
    while (cut := _KIND.sub("", want)) != want:
        want = cut
    want = _plain(want)
    hits = []
    for words in lines if want else []:
        for i in range(len(words)):
            for j in range(i + 1, len(words) + 1):
                if _plain(" ".join(str(w[0]) for w in words[i:j])) != want:
                    continue
                left, right = words[i][1], words[j - 1][1] + words[j - 1][3]
                top = min(w[2] for w in words[i:j])
                bottom = max(w[2] + w[4] for w in words[i:j])
                line = " ".join(str(w[0]) for w in words)
                hits.append((round((left + right) / 2), round((top + bottom) / 2), line))
    return hits


def asks_for_secret(lines: list[list[list]]) -> bool:
    """A password, PIN or card-code label is written there."""
    return any(_SECRET.search(" ".join(str(w[0]) for w in words)) for words in lines)


def text_of(lines: list[list[list]]) -> str:
    """All recognised words, one line each."""
    return "\n".join(" ".join(str(w[0]) for w in words) for words in lines)


def to_png(img: Any) -> bytes:
    buffer = io.BytesIO()
    img.save(buffer, format="PNG")
    return buffer.getvalue()
