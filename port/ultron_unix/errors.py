"""Exceptions raised by the Linux/macOS platform layer."""

from __future__ import annotations


class PlatformError(RuntimeError):
    """The platform refused or failed the operation."""


class UnsupportedFeature(PlatformError):
    """The feature cannot work in this session (wrong display server, missing tool)."""

    def __init__(self, feature: str, reason: str, alternative: str = "") -> None:
        self.feature = feature
        self.reason = reason
        self.alternative = alternative
        message = f"{feature}: {reason}"
        if alternative:
            message += f" (try: {alternative})"
        super().__init__(message)


class CommandMissing(PlatformError):
    """An external helper binary this operation needs is not installed."""

    def __init__(self, command: str, hint: str = "") -> None:
        self.command = command
        self.hint = hint
        message = f"{command} is not installed"
        super().__init__(f"{message} ({hint})" if hint else message)
