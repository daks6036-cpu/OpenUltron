"""Window management on sway/i3 through `swaymsg -t get_tree`."""

from __future__ import annotations

import json
from typing import Any

from ultron_unix import shell
from ultron_unix.windows.base import Window, WindowBackend


def _walk(node: dict[str, Any], out: list[dict[str, Any]]) -> None:
    if node.get("type") in ("con", "floating_con") and node.get("name"):
        out.append(node)
    for child in node.get("nodes", []) + node.get("floating_nodes", []):
        _walk(child, out)


class SwayWindows(WindowBackend):
    name = "sway"

    def list(self) -> list[Window]:
        result = shell.run(["swaymsg", "-t", "get_tree", "-r"], timeout=8)
        if not result.ok:
            return []
        try:
            tree = json.loads(result.out)
        except ValueError:
            return []
        nodes: list[dict[str, Any]] = []
        _walk(tree, nodes)
        windows: list[Window] = []
        for node in nodes:
            rect = node.get("rect") or {}
            windows.append(
                Window(
                    id=str(node.get("id")),
                    title=node.get("name") or "",
                    app=node.get("app_id")
                    or (node.get("window_properties") or {}).get("class", ""),
                    pid=(node.get("pid") or None),
                    rect=(
                        int(rect.get("x", 0)),
                        int(rect.get("y", 0)),
                        int(rect.get("width", 0)),
                        int(rect.get("height", 0)),
                    ),
                    workspace=(
                        node.get("workspace") if isinstance(node.get("workspace"), int) else None
                    ),
                    focused=bool(node.get("focused")),
                    backend="sway",
                )
            )
        windows.sort(key=lambda window: not window.focused)
        return windows

    def focus(self, window: Window) -> bool:
        return shell.run(["swaymsg", f"[con_id={window.id}]", "focus"], timeout=5).ok

    def close(self, window: Window) -> bool:
        return shell.run(["swaymsg", f"[con_id={window.id}]", "kill"], timeout=5).ok
