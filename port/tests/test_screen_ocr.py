"""OCR output shape and Pilot's word matching (the same rules as upstream)."""

from __future__ import annotations

from importlib import import_module

from ultron_unix.compat import screen_text

ocr_mod = import_module("ultron_unix.screen.read_text")

WORDS = [
    [["Save", 20, 10, 50, 12], ["As", 80, 10, 30, 12]],
    [["Cancel", 20, 40, 60, 12]],
]


def test_find_locates_the_middle_of_the_written_words():
    assert screen_text.find(WORDS, "Save As") == [(65, 16, "Save As")]
    assert screen_text.find(WORDS, "the Save As button") == [(65, 16, "Save As")]
    assert screen_text.find(WORDS, "'save as'") == [(65, 16, "Save As")]
    assert screen_text.find(WORDS, "open") == []


def test_find_needs_every_word_of_the_target():
    assert screen_text.find(WORDS, "Save") == [(45, 16, "Save As")]
    assert screen_text.find(WORDS, "Save Cancel") == []


def test_asks_for_secret_recognises_password_labels():
    def line(text: str):
        return [[[word, 0, 0, 10, 10] for word in text.split()]]

    assert screen_text.asks_for_secret(line("Enter PIN")) is True
    assert screen_text.asks_for_secret(line("Password")) is True
    assert screen_text.asks_for_secret(line("Şifre")) is True
    assert screen_text.asks_for_secret(line("Spinning")) is False
    assert screen_text.asks_for_secret(line("Search")) is False


class FakeImage:
    def __init__(self) -> None:
        self.width = 400
        self.height = 200
        self.saved = 0
        self.resized: tuple[int, int] | None = None

    def save(self, path: str) -> None:
        with open(path, "wb") as handle:
            handle.write(b"png")
        self.saved += 1

    def resize(self, size):
        self.resized = size
        self.width, self.height = size
        return self


TSV = (
    "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
    "5\t1\t1\t1\t1\t1\t100\t50\t40\t20\t96\tSave\n"
    "5\t1\t1\t1\t1\t2\t150\t50\t30\t20\t95\tAs\n"
    "5\t1\t1\t1\t2\t1\t100\t90\t60\t20\t93\tCancel\n"
)


def test_ocr_returns_lines_of_words(monkeypatch, fake_shell):
    fake_shell.install(monkeypatch, replace={"tesseract": "/usr/bin/tesseract"})

    def handler(argv):
        # tesseract writes <output_base>.tsv next to the image.
        with open(argv[2] + ".tsv", "w", encoding="utf-8") as handle:
            handle.write(TSV)
        return ""

    fake_shell.responses["tesseract"] = handler
    image = FakeImage()

    lines = ocr_mod.ocr(image, scale=1)

    assert lines == [
        [["Save", 100.0, 50.0, 40.0, 20.0], ["As", 150.0, 50.0, 30.0, 20.0]],
        [["Cancel", 100.0, 90.0, 60.0, 20.0]],
    ]
    assert fake_shell.calls[-1][:2] == ["tesseract", fake_shell.calls[-1][1]]


def test_ocr_scales_coordinates_back_down(monkeypatch, fake_shell):
    fake_shell.install(monkeypatch, replace={"tesseract": "/usr/bin/tesseract"})

    def handler(argv):
        with open(argv[2] + ".tsv", "w", encoding="utf-8") as handle:
            handle.write(TSV)
        return ""

    fake_shell.responses["tesseract"] = handler
    image = FakeImage()

    lines = ocr_mod.ocr(image, scale=2)

    assert image.resized == (800, 400)
    assert lines[0][0] == ["Save", 50.0, 25.0, 20.0, 10.0]


def test_ocr_returns_none_without_tesseract(fake_shell):
    assert ocr_mod.ocr(FakeImage()) is None
    assert screen_text.ocr(FakeImage()) is None


def test_text_of_joins_recognised_words():
    assert screen_text.text_of(WORDS) == "Save As\nCancel"
