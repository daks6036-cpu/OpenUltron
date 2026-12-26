"""Guards against the port quietly drifting from the upstream surface.

These tests read ``src/ultron`` and the manifest in ``tools/parity_report.py``.
They are the reason a new Windows-only file cannot slip in unnoticed.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import parity_report as parity  # noqa: E402


def test_every_windows_touchpoint_has_an_owner():
    scanned = parity.scan_touchpoints()
    listed = {touchpoint.path for touchpoint in parity.TOUCHPOINTS}
    assert not [path for path in scanned if path not in listed], (
        "new Windows-bound files appeared in src/: add them to TOUCHPOINTS "
        "in port/tools/parity_report.py with an owner"
    )


def test_manifest_paths_exist_in_the_upstream_tree():
    missing = [
        touchpoint.path
        for touchpoint in parity.TOUCHPOINTS
        if not (parity.SRC_ROOT / touchpoint.path).exists()
    ]
    assert not missing, f"manifest points at files that do not exist: {missing}"


@pytest.mark.parametrize(
    "touchpoint",
    [t for t in parity.TOUCHPOINTS if t.status == parity.PORTED],
    ids=lambda t: t.path,
)
def test_ported_modules_keep_the_upstream_api(touchpoint):
    result = parity.check_api(touchpoint)
    assert result.get("checked"), result.get("error")
    assert not result["missing"], f"{touchpoint.owner} is missing {result['missing']}"


@pytest.mark.parametrize(
    "touchpoint",
    [t for t in parity.TOUCHPOINTS if t.status == parity.PORTED],
    ids=lambda t: t.path,
)
def test_ported_modules_exist_and_import(touchpoint):
    assert parity.load(touchpoint.owner) is not None


def test_report_counts_add_up():
    data = parity.report()
    counts = data["counts"]
    assert sum(counts.values()) == len(parity.TOUCHPOINTS)
    assert data["scanned"] >= len(data["windows_api_files"])


def test_render_mentions_every_remaining_file():
    text = parity.render(parity.report())
    for path in parity.report()["unported_windows_api"]:
        assert path in text


def test_hosting_surfaces_are_where_the_manifest_says():
    rows = parity.surface_rows()
    assert rows, "the server layer must keep its surface manifest"
    broken = [
        f"{row['name']}: owner={row['owner']} ok={row['owner_ok']} "
        f"evidence={row['evidence']} ok={row['evidence_ok']}"
        for row in rows
        if not row["owner_ok"] or not row["evidence_ok"]
    ]
    assert not broken, "the hosting surface drifted from its manifest: " + "; ".join(broken)


def test_parity_markdown_lists_every_surface_and_current_counts():
    text = (Path(__file__).resolve().parents[1] / "PARITY.md").read_text(encoding="utf-8")
    for surface in parity.SURFACES:
        assert surface.owner in text, f"{surface.owner} is missing from PARITY.md"
        assert surface.evidence.split("/")[-1] in text
    assert "Server hosting surface" in text
    counts = parity.report()["counts"]
    assert f"**{counts[parity.PORTED]} ported**" in text
