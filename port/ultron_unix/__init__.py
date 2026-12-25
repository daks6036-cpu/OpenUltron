"""Linux and macOS platform layer for Ultron.

Ultron's desktop code was written against Win32: UI Automation for the element
tree, ``ctypes.windll.user32`` for the mouse and keyboard, ``winreg`` for
startup apps, PowerShell for OCR, and so on. This package is the port of that
layer to Linux and macOS, with the same public surface so the rest of Ultron
can be pointed at it without edits.

Two ways to use it:

``ultron_unix.activate()``
    Register the ported modules under their upstream names
    (``ultron.server.pc_control`` and friends) so existing call sites resolve
    here. Nothing in ``src/ultron`` is modified.

direct import
    ``from ultron_unix.compat import pc_control`` and call it yourself.
"""

from __future__ import annotations

__all__ = ["__version__", "activate", "capabilities"]

__version__ = "0.1.0"


def activate(*, only: list[str] | None = None, force: bool = False) -> list[str]:
    """Install the ported modules under their upstream ``ultron.*`` names.

    Returns the dotted names that were actually swapped. Import of
    :mod:`ultron_unix.activation` is deferred so that importing this package
    stays cheap and free of side effects.
    """
    from ultron_unix.activation import activate as _activate

    return _activate(only=only, force=force)
