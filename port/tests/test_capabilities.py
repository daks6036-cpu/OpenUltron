"""The capability matrix: what works, what does not, and why."""

from __future__ import annotations

import pytest

from ultron_unix import capabilities
from ultron_unix.errors import UnsupportedFeature


def test_matrix_covers_every_feature():
    matrix = capabilities.matrix()
    assert capabilities.SCREEN_OCR in matrix
    assert all(set(info) == {"available", "reason"} for info in matrix.values())


def test_unknown_feature_is_a_programming_error():
    with pytest.raises(KeyError):
        capabilities.available("telepathy")


def test_missing_tesseract_explains_the_fix(fake_shell):
    capabilities.refresh()
    assert capabilities.available(capabilities.SCREEN_OCR) is False
    assert "tesseract" in capabilities.reason(capabilities.SCREEN_OCR)


def test_installed_tesseract_flips_the_capability(monkeypatch, fake_shell):
    fake_shell.install(monkeypatch, replace={"tesseract": "/usr/bin/tesseract"})
    capabilities.refresh()
    assert capabilities.available(capabilities.SCREEN_OCR) is True
    assert capabilities.reason(capabilities.SCREEN_OCR) == ""


def test_x11_always_has_pointer_input(desktop_env, fake_shell):
    desktop_env(session="x11", desktop="gnome")
    capabilities.refresh()
    assert capabilities.available(capabilities.INPUT_POINTER) is True
    assert capabilities.available(capabilities.INPUT_ABSOLUTE_POINTER) is True


def test_wayland_without_ydotool_has_no_pointer(desktop_env, fake_shell):
    desktop_env(session="wayland", desktop="gnome")
    capabilities.refresh()
    assert capabilities.available(capabilities.INPUT_POINTER) is False
    assert "ydotool" in capabilities.reason(capabilities.INPUT_POINTER)


def test_wayland_never_claims_an_absolute_pointer(desktop_env, fake_shell):
    desktop_env(session="wayland", desktop="gnome")
    capabilities.refresh()
    assert capabilities.available(capabilities.INPUT_ABSOLUTE_POINTER) is False
    assert "Wayland" in capabilities.reason(capabilities.INPUT_ABSOLUTE_POINTER)


def test_headless_session_has_no_display_features(desktop_env, fake_shell):
    desktop_env(session="headless", desktop="")
    capabilities.refresh()
    assert capabilities.available(capabilities.WINDOWS_ENUMERATE) is False
    assert capabilities.available(capabilities.SCREEN_CAPTURE) is False


def test_require_raises_unsupported_feature(fake_shell):
    capabilities.refresh()
    with pytest.raises(UnsupportedFeature) as error:
        capabilities.require(capabilities.SCREEN_OCR)
    assert error.value.feature == capabilities.SCREEN_OCR


def test_missing_returns_only_the_unavailable_ones(fake_shell, desktop_env):
    desktop_env(session="x11", desktop="gnome")
    capabilities.refresh()
    missing = capabilities.missing()
    assert capabilities.SCREEN_OCR in missing
    assert capabilities.INPUT_POINTER not in missing


def test_unsupported_os_reports_itself(desktop_env):
    desktop_env(session="x11", desktop="gnome", os_name="win32")
    capabilities.refresh()
    assert capabilities.available(capabilities.INPUT_POINTER) is False
    assert "not a target of this port" in capabilities.reason(capabilities.INPUT_POINTER)
