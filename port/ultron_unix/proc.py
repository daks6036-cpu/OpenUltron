"""Process-level helpers: kill trees cleanly, read idle time, system status."""

from __future__ import annotations

import os
import shutil
import signal
import time
from typing import Any

from ultron_unix import capabilities, detect, shell


def descendants(pid: int) -> list[Any]:
    """All processes below *pid* (children, grandchildren, ...)."""
    import psutil

    try:
        parent = psutil.Process(pid)
    except psutil.Error:
        return []
    try:
        return parent.children(recursive=True)
    except psutil.Error:
        return []


def terminate(procs: list[Any], *, timeout: float = 5.0) -> list[Any]:
    """SIGTERM then SIGKILL survivors. Returns the processes still alive."""
    import psutil

    for proc in procs:
        try:
            proc.terminate()
        except psutil.Error:
            pass
    _gone, alive = psutil.wait_procs(procs, timeout=timeout)
    for proc in alive:
        try:
            proc.kill()
        except psutil.Error:
            pass
    if alive:
        _gone, alive = psutil.wait_procs(alive, timeout=2.0)
    return alive


def kill_tree(pid: int, *, timeout: float = 5.0) -> bool:
    """Terminate a process and everything it spawned. True when all are gone."""
    return not terminate(descendants(pid) + _self(pid), timeout=timeout)


def _self(pid: int) -> list[Any]:
    import psutil

    try:
        return [psutil.Process(pid)]
    except psutil.Error:
        return []


def running(names: set[str]) -> list[Any]:
    """Processes whose executable name (sans .exe) is in *names*, owned by us."""
    import psutil

    wanted = {name.lower().removesuffix(".exe") for name in names}
    found = []
    for proc in psutil.process_iter(["name", "username"]):
        exe = (proc.info.get("name") or "").lower().removesuffix(".exe")
        if exe in wanted and proc.info.get("username"):
            found.append(proc)
    return found


def idle_seconds() -> float | None:
    """Seconds since the last keyboard/mouse input, or None if unknowable."""
    if detect.is_macos():
        return _idle_macos()
    if detect.session() == detect.X11:
        via_xss = _idle_x11()
        if via_xss is not None:
            return via_xss
    if shell.has("xprintidle"):
        result = shell.run(["xprintidle"], timeout=3)
        if result.ok and result.out.strip().isdigit():
            return int(result.out.strip()) / 1000
    return None


def _idle_macos() -> float | None:
    result = shell.run(["ioreg", "-c", "IOHIDSystem", "-d", "4"], timeout=5)
    if not result.ok:
        return None
    for line in result.lines():
        if "HIDIdleTime" in line:
            digits = "".join(ch for ch in line.split("=")[-1] if ch.isdigit())
            if digits:
                return int(digits) / 1e9  # nanoseconds
    return None


def _idle_x11() -> float | None:
    """XScreenSaver idle via libXss, no helper binary needed."""
    from ultron_unix import xlib

    return xlib.idle_seconds()


def system_status(top: int = 6) -> dict[str, Any]:
    """CPU / RAM / disk plus the heaviest apps — the `system_status` tool's data."""
    import psutil

    root = "/" if detect.is_linux() else "/"
    try:
        disk = shutil.disk_usage(root)
    except OSError:
        disk = shutil.disk_usage(os.path.expanduser("~"))
    mem = psutil.virtual_memory()

    heavy: dict[str, float] = {}
    for proc in psutil.process_iter(["name", "memory_info"]):
        try:
            name = (proc.info.get("name") or "?").removesuffix(".exe")
            heavy[name] = heavy.get(name, 0.0) + proc.info["memory_info"].rss / 2**20
        except (psutil.Error, AttributeError, KeyError, TypeError):
            pass
    top_apps = sorted(heavy.items(), key=lambda item: -item[1])[:top]
    return {
        "cpu_pct": psutil.cpu_percent(0.3),
        "ram_used_pct": mem.percent,
        "ram_free_gb": round(mem.available / 2**30, 1),
        "disk_free_gb": round(disk.free / 2**30, 1),
        "disk_used_pct": round(disk.used / disk.total * 100),
        "top_apps_by_memory": [{"app": name, "ram_mb": round(mb)} for name, mb in top_apps],
        "session": detect.session(),
        "idle_seconds": round(idle) if (idle := idle_seconds()) is not None else None,
    }


def wait_for_exit(pid: int, *, timeout: float = 5.0) -> bool:
    import psutil

    try:
        psutil.Process(pid).wait(timeout=timeout)
    except psutil.Error:
        return False
    except Exception:
        return False
    return True


def signal_name(sig: int) -> str:
    try:
        return signal.Signals(sig).name
    except ValueError:
        return str(sig)


__all__ = [
    "capabilities",
    "descendants",
    "idle_seconds",
    "kill_tree",
    "running",
    "signal_name",
    "system_status",
    "terminate",
    "time",
    "wait_for_exit",
]
