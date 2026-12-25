"""The doctor command: the report users paste into bug reports."""

from __future__ import annotations

import json

from ultron_unix import doctor


def test_collect_has_platform_tools_capabilities_paths():
    data = doctor.collect()
    assert set(data) == {"platform", "tools", "capabilities", "paths"}
    assert "wmctrl" in data["tools"]
    assert data["paths"]["config"].endswith("ultron")


def test_render_is_human_readable():
    text = doctor.render(doctor.collect())
    assert "Ultron on Linux/macOS" in text
    assert "Capabilities" in text
    assert "Paths" in text


def test_json_output_is_valid(capsys):
    assert doctor.main(["--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["platform"]["session"] in {"x11", "wayland", "quartz", "headless"}


def test_strict_mode_fails_when_something_is_missing(capsys):
    code = doctor.main(["--strict", "--json"])
    payload = json.loads(capsys.readouterr().out)
    any_missing = any(not info["available"] for info in payload["capabilities"].values())
    assert code == (1 if any_missing else 0)
