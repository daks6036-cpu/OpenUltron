"""Drop-in replacements for the Windows-bound modules in ``src/ultron/server``.

Each module here keeps the upstream public surface (``TOOLS``, ``NAMES``,
``run``, ``execute`` and the helpers other modules import) so
``ultron_unix.activate()`` can slot it in without touching ``src/ultron``.
"""

from __future__ import annotations

__all__ = [
    "app_tracker",
    "assistant_tools",
    "browser_control",
    "desktop_control",
    "pc_control",
    "pilot_mode",
    "screen_text",
]
