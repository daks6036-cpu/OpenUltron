"""Install the ported modules under their upstream ``ultron.*`` names.

The port keeps ``src/ultron`` untouched, so nothing here edits or monkeypatches
the upstream source tree: it replaces entries in ``sys.modules`` and rebinds the
attribute on the parent package. After :func:`activate`, an existing call such as

    from ultron.server import pc_control
    pc_control.run("open_app", {"name": "Firefox"}, "open firefox")

executes the Linux/macOS implementation, while every other Ultron module stays
exactly as it was.
"""

from __future__ import annotations

import importlib
import sys
from types import ModuleType

# upstream module -> replacement
MODULES: dict[str, str] = {
    "ultron.server.pc_control": "ultron_unix.compat.pc_control",
    "ultron.server.screen_text": "ultron_unix.compat.screen_text",
    "ultron.server.app_tracker": "ultron_unix.compat.app_tracker",
    "ultron.server.assistant_tools": "ultron_unix.compat.assistant_tools",
    "ultron.server.browser_control": "ultron_unix.compat.browser_control",
    "ultron.server.desktop_control": "ultron_unix.compat.desktop_control",
    "ultron.server.pilot_mode": "ultron_unix.compat.pilot_mode",
}

_ACTIVE: list[str] = []


def _upstream_available(module: str) -> bool:
    try:
        importlib.import_module(module)
    except Exception:
        return False
    return True


def activate(*, only: list[str] | None = None, force: bool = False) -> list[str]:
    """Swap in the ported modules. Returns the upstream names that were swapped."""
    wanted = [name for name in MODULES if not only or name in set(only)]
    swapped: list[str] = []
    for upstream in wanted:
        replacement = MODULES[upstream]
        package_name, _, attribute = upstream.rpartition(".")
        module: ModuleType = importlib.import_module(replacement)
        if upstream in _ACTIVE and not force:
            continue
        sys.modules[upstream] = module
        try:
            package = importlib.import_module(package_name)
        except Exception:
            package = None
        if package is not None:
            setattr(package, attribute, module)
        swapped.append(upstream)
        if upstream not in _ACTIVE:
            _ACTIVE.append(upstream)
    return swapped


def deactivate() -> list[str]:
    """Restore the upstream modules (mostly useful in tests)."""
    restored: list[str] = []
    for upstream in list(_ACTIVE):
        package_name, _, attribute = upstream.rpartition(".")
        module = sys.modules.pop(upstream, None)
        if module is not None:
            try:
                package = importlib.import_module(package_name)
            except Exception:
                package = None
            if package is not None and getattr(package, attribute, None) is module:
                delattr(package, attribute)
        _ACTIVE.remove(upstream)
        restored.append(upstream)
    return restored


def active() -> list[str]:
    """Upstream names currently served by this package."""
    return list(_ACTIVE)


def check() -> dict[str, dict[str, str | bool]]:
    """Report whether each upstream module is importable and swapped."""
    report: dict[str, dict[str, str | bool]] = {}
    for upstream, replacement in MODULES.items():
        report[upstream] = {
            "replacement": replacement,
            "upstream_importable": _upstream_available(upstream),
            "active": upstream in _ACTIVE,
        }
    return report
