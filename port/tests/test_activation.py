"""activate()/deactivate() swap modules without touching src/ultron."""

from __future__ import annotations

import sys

import pytest

from ultron_unix import activation

pytest.importorskip("ultron.server.pc_control", reason="the Ultron source tree is not on sys.path")


@pytest.fixture(autouse=True)
def _clean():
    activation.deactivate()
    yield
    activation.deactivate()


def test_activate_rebinds_sys_modules_and_the_package_attribute():
    import ultron.server.pc_control as upstream  # noqa: F401 - import for side effects

    import ultron_unix.compat.pc_control as ported

    swapped = activation.activate(only=["ultron.server.pc_control"], force=True)

    assert swapped == ["ultron.server.pc_control"]
    assert sys.modules["ultron.server.pc_control"] is ported
    from ultron.server import pc_control as via_package

    assert via_package is ported
    # The ported module is the one that runs, and it answers real calls.
    assert ported.run("system_status", {}, "")["ram_used_pct"] >= 0


def test_deactivate_restores_the_original_module():
    activation.activate(only=["ultron.server.pc_control"], force=True)
    assert activation.active() == ["ultron.server.pc_control"]

    activation.deactivate()

    assert activation.active() == []
    import ultron.server.pc_control as restored

    assert "ultron_unix" not in restored.__name__


def test_check_reports_reachability():
    report = activation.check()
    entry = report["ultron.server.pc_control"]
    assert entry["replacement"] == "ultron_unix.compat.pc_control"
    assert entry["upstream_importable"] is True
    assert entry["active"] is False


def test_activating_twice_is_idempotent():
    first = activation.activate(only=["ultron.server.screen_text"], force=True)
    second = activation.activate(only=["ultron.server.screen_text"])
    assert first == ["ultron.server.screen_text"]
    assert second == []


def test_assistant_tools_is_activated_and_keeps_the_hud_hook():
    """ultron_brain reads _HUD_LISTENING off the module object; the port has it."""
    import ultron_unix.compat.assistant_tools as ported

    assert activation.MODULES["ultron.server.assistant_tools"] == (
        "ultron_unix.compat.assistant_tools"
    )
    swapped = activation.activate(only=["ultron.server.assistant_tools"], force=True)
    assert swapped == ["ultron.server.assistant_tools"]
    assert sys.modules["ultron.server.assistant_tools"] is ported
    from ultron.server import assistant_tools as via_package

    assert via_package is ported
    assert via_package._HUD_LISTENING == {"at": 0.0}
    assert len(via_package.NAMES) == 18


def test_desktop_control_is_activated_and_keeps_the_shared_state():
    """pilot_cursor and pc_control read CURSOR/press/focus off the module object."""
    import ultron_unix.compat.desktop_control as ported

    swapped = activation.activate(only=["ultron.server.desktop_control"], force=True)
    assert swapped == ["ultron.server.desktop_control"]
    from ultron.server import desktop_control as via_package

    assert via_package is ported
    assert set(via_package.NAMES) == ported.NAMES
    assert via_package.CURSOR["state"] == "idle"
    assert via_package.HALT() is False
    assert callable(via_package.focus)


def test_pilot_mode_is_activated_and_keeps_the_hud_surface():
    import ultron_unix.compat.pilot_mode as ported

    swapped = activation.activate(only=["ultron.server.pilot_mode"], force=True)
    assert swapped == ["ultron.server.pilot_mode"]
    from ultron.server import pilot_mode as via_package

    assert via_package is ported
    assert set(via_package.STATE) == {"on", "at", "status", "step", "since", "took"}
    assert via_package.parse('click "Save"')[0] == "click"
    assert via_package.is_a_request("open the calculator") is True


def test_browser_control_is_activated_and_keeps_its_tools():
    import ultron_unix.compat.browser_control as ported

    swapped = activation.activate(only=["ultron.server.browser_control"], force=True)
    assert swapped == ["ultron.server.browser_control"]
    from ultron.server import browser_control as via_package

    assert via_package is ported
    assert len(via_package.TOOLS) == 6
    assert via_package.PROFILE_DIR.name == "browser-profile"
