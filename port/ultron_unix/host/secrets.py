"""API keys: generation, storage with 0600 permissions, and safe display.

A key is the only thing standing between the internet and Ultron's shell, file
and browser tools, so it gets the same treatment as an SSH private key: its own
file, owner-only mode, never logged, only a fingerprint printed.
"""

from __future__ import annotations

import hashlib
import os
import secrets
import stat
from dataclasses import dataclass
from pathlib import Path

from ultron_unix.errors import PlatformError

KEY_PREFIX = "ultron_"
KEY_BYTES = 32  # 256 bits of entropy -> 43 url-safe characters
MIN_GOOD_LENGTH = 24
FILE_MODE = 0o600
DIR_MODE = 0o700  # a directory needs +x to be usable at all


class KeyError_(PlatformError):
    """The API key file is missing, unreadable, or has unsafe permissions."""


def generate_api_key() -> str:
    """A fresh 256-bit key, prefixed so leaked strings are recognisable."""
    return KEY_PREFIX + secrets.token_urlsafe(KEY_BYTES)


def fingerprint(api_key: str) -> str:
    """A stable, non-reversible short id for logs: e.g. ``sha256:1f3a…c2``."""
    if not api_key:
        return "none"
    digest = hashlib.sha256(api_key.encode("utf-8")).hexdigest()
    return f"sha256:{digest[:6]}…{digest[-4:]}"


def constant_time_equal(left: str, right: str) -> bool:
    """Compare two secrets without leaking their length or content via timing."""
    return secrets.compare_digest(left.encode("utf-8"), right.encode("utf-8"))


def safe_mode(path: Path) -> bool:
    """True when nobody but the owner can read the secret."""
    try:
        mode = stat.S_IMODE(path.stat().st_mode)
    except OSError:
        return False
    return mode & 0o077 == 0


def read_key_file(path: Path, *, strict_permissions: bool = True) -> str:
    """Read a key file, insisting it is owner-only by default."""
    try:
        if path.is_symlink():
            raise KeyError_(f"{path} is a symlink; keep the key in a plain file you control")
        text = path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return ""
    except OSError as exc:
        raise KeyError_(f"cannot read {path}: {exc}") from exc
    if strict_permissions and not safe_mode(path):
        raise KeyError_(
            f"{path} is readable by other users: run `chmod 600 {path}` "
            "(an API key is as sensitive as a password)"
        )
    return text


def write_key_file(path: Path, key: str, *, force: bool = False) -> Path:
    """Write *key* to *path* atomically with mode 0600, never following symlinks."""
    path = path.expanduser()
    if path.exists() and not force:
        raise KeyError_(f"{path} already exists; use --force to replace it")
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        if stat.S_IMODE(path.parent.stat().st_mode) & 0o077:
            path.parent.chmod(DIR_MODE)
    except OSError:  # not ours to tighten (e.g. /etc/ultron as a normal user)
        pass
    temporary = path.with_name(f".{path.name}.tmp{os.getpid()}")
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(temporary, flags, FILE_MODE)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(key.strip() + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink(missing_ok=True)
    path.chmod(FILE_MODE)
    return path


@dataclass(frozen=True)
class KeyMaterial:
    """The resolved key plus where it came from (for diagnostics)."""

    key: str
    path: Path | None = None
    source: str = "env"

    def fingerprint(self) -> str:
        return fingerprint(self.key)

    def present(self) -> bool:
        return bool(self.key)

    def strong_enough(self) -> bool:
        return len(self.key) >= MIN_GOOD_LENGTH


def load_key_material(*, explicit_key: object = None, key_file: Path) -> KeyMaterial:
    """Environment first, then the key file; ``KeyMaterial('')`` when neither exists."""
    if isinstance(explicit_key, str) and explicit_key.strip():
        return KeyMaterial(explicit_key.strip(), None, "env")
    key = read_key_file(Path(key_file).expanduser())
    return KeyMaterial(key, Path(key_file).expanduser(), "file" if key else "none")


def write_key_material(path: Path, *, force: bool = False) -> KeyMaterial:
    """Generate and store a new key material set."""
    key = generate_api_key()
    stored = write_key_file(path, key, force=force)
    return KeyMaterial(key, stored, "file")


__all__ = [
    "DIR_MODE",
    "FILE_MODE",
    "KEY_PREFIX",
    "MIN_GOOD_LENGTH",
    "KeyError_",
    "KeyMaterial",
    "constant_time_equal",
    "fingerprint",
    "generate_api_key",
    "load_key_material",
    "read_key_file",
    "safe_mode",
    "write_key_file",
    "write_key_material",
]
