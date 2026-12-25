"""The single place this package runs external commands.

Everything that shells out goes through :func:`run` / :func:`which`, which keeps
the rest of the port testable: tests monkeypatch these two functions instead of
spawning real dconf, pactl or osascript processes.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass


@dataclass(frozen=True)
class Result:
    """Outcome of one command."""

    ok: bool
    code: int
    out: str
    err: str

    def lines(self) -> list[str]:
        return [line for line in self.out.splitlines() if line.strip()]


def which(name: str) -> str | None:
    """Absolute path of *name* on PATH, or None."""
    return shutil.which(name)


def has(name: str) -> bool:
    return which(name) is not None


def has_all(*names: str) -> bool:
    return all(has(name) for name in names)


def run(
    argv: list[str],
    *,
    timeout: float = 10.0,
    input: bytes | str | None = None,  # noqa: A002 - mirrors subprocess
    env: dict[str, str] | None = None,
    check: bool = False,
) -> Result:
    """Run *argv* and capture its output.

    Never raises for a non-zero exit: callers decide what a failure means.
    Missing binaries and timeouts come back as ``ok=False`` results so a
    degraded desktop (no pactl, no wmctrl) degrades instead of crashing.
    """
    payload = input.encode() if isinstance(input, str) else input
    try:
        proc = subprocess.run(  # noqa: S603 - argv lists only, never a shell string
            argv,
            capture_output=True,
            input=payload,
            timeout=timeout,
            env=env,
            check=False,
        )
    except FileNotFoundError:
        return Result(False, 127, "", f"{argv[0]}: command not found")
    except subprocess.TimeoutExpired:
        return Result(False, 124, "", f"{argv[0]}: timed out after {timeout:g}s")
    except OSError as exc:
        return Result(False, 126, "", f"{argv[0]}: {exc}")

    result = Result(
        ok=proc.returncode == 0,
        code=proc.returncode,
        out=proc.stdout.decode("utf-8", "replace"),
        err=proc.stderr.decode("utf-8", "replace"),
    )
    if check and not result.ok:
        raise RuntimeError(f"{' '.join(argv)} failed ({result.code}): {result.err.strip()}")
    return result


def spawn(
    argv: list[str],
    *,
    env: dict[str, str] | None = None,
    cwd: str | None = None,
    quiet: bool = True,
) -> subprocess.Popen:
    """Start a detached process (a GUI app, a daemon) and return its handle."""
    merged = dict(os.environ) if env is None else {**os.environ, **env}
    return subprocess.Popen(  # noqa: S603 - argv lists only
        argv,
        env=merged,
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL if quiet else None,
        stderr=subprocess.DEVNULL if quiet else None,
        start_new_session=True,  # survives Ultron exiting / Ctrl-C
    )
