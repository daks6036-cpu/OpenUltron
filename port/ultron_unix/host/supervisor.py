"""Keep the server up: restart it when it dies, and when it stops answering.

"The server expired" has two shapes, and they need different answers:

* the process is gone — a crash, an OOM kill, a lost terminal, a machine that
  rebooted. systemd/launchd handle that when Ultron is installed as a service;
  :func:`supervise` handles it when somebody just runs ``ultron-unix server run``
  on a box with no service manager.
* the process is alive but the socket is dead — a hung engine client, a wedged
  worker, a port stolen by a half-closed listener. Nothing restarts a process
  that is still there, so the supervisor checks ``/healthz`` itself and restarts
  the server when the answers stop.

The supervisor is a thin parent: it runs the same command line as a child, logs
why it restarted, and forwards SIGTERM/SIGINT so the child still drains.
"""

from __future__ import annotations

import logging
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

logger = logging.getLogger(__name__)

ALWAYS = "always"
ON_FAILURE = "on-failure"
NEVER = "never"
MODES = (ALWAYS, ON_FAILURE, NEVER)


class Child(Protocol):
    """The bit of ``subprocess.Popen`` the supervisor needs (tests fake it)."""

    pid: int

    def poll(self) -> int | None: ...

    def terminate(self) -> None: ...

    def wait(self, timeout: float | None = None) -> int: ...

    def kill(self) -> None: ...


@dataclass
class RestartPolicy:
    """When to bring the server back, and how to notice it stopped answering."""

    mode: str = ON_FAILURE
    delay_s: float = 3.0
    max_backoff_s: float = 60.0
    max_restarts: int = 0  # 0 = keep trying forever
    health_url: str = ""
    health_interval_s: float = 30.0
    health_misses: int = 3
    health_timeout_s: float = 5.0
    stop_timeout_s: float = 20.0

    def errors(self) -> list[str]:
        problems = []
        if self.mode not in MODES:
            problems.append(f"restart mode must be one of {', '.join(MODES)}")
        if self.delay_s < 0:
            problems.append("restart delay cannot be negative")
        if self.health_misses < 1:
            problems.append("health-misses must be at least 1")
        if self.health_interval_s <= 0:
            problems.append("health-interval must be positive")
        return problems

    @property
    def watching(self) -> bool:
        return bool(self.health_url) and self.mode != NEVER


def child_command(argv: list[str]) -> list[str]:
    """The command that runs one server: same interpreter, same arguments."""
    return [sys.executable, "-m", "ultron_unix.entry", *argv]


def healthy(url: str, timeout: float = 5.0) -> bool:
    """Is /healthz answering 200? Any answer other than that is a miss."""
    request = urllib.request.Request(  # noqa: S310 - operator-supplied local URL
        url, headers={"User-Agent": "ultron-unix-supervisor"}
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            return 200 <= response.status < 300
    except (urllib.error.URLError, OSError, ValueError):
        return False


def _stop(child: Child, timeout: float) -> None:
    """Ask the child to stop, then insist. Never leaves it running."""
    try:
        child.terminate()
    except OSError:  # already gone
        return
    try:
        child.wait(timeout=timeout)
        return
    except subprocess.TimeoutExpired:
        logger.warning("server did not stop in %.0f s; killing it", timeout)
    try:
        child.kill()
        child.wait(timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        logger.error("server would not die; the supervisor is giving up on it")


@dataclass
class Supervisor:
    """Runs one server as a child and keeps it answering."""

    policy: RestartPolicy
    argv: list[str]
    spawn: Callable[[list[str]], Child] = field(
        default=lambda argv: subprocess.Popen(argv)  # noqa: S603 - our own argv
    )
    sleep_for: Callable[[float], None] = time.sleep
    check: Callable[[str, float], bool] = healthy
    clock: Callable[[], float] = time.monotonic
    stopping: bool = False
    restarts: int = 0

    def _sleep_until(self, seconds: float) -> bool:
        """Sleep in small steps so a SIGTERM is noticed at once. False if stopping."""
        deadline = self.clock() + max(0.0, seconds)
        while self.clock() < deadline:
            if self.stopping:
                return False
            self.sleep_for(min(0.25, max(0.0, deadline - self.clock())))
        return not self.stopping

    def _handle(self, signum: int, _frame: Any) -> None:
        logger.info("supervisor: %s received, stopping the server", signal.Signals(signum).name)
        self.stopping = True

    def install_signals(self) -> None:
        for name in ("SIGTERM", "SIGINT", "SIGHUP"):
            if hasattr(signal, name):
                try:
                    signal.signal(getattr(signal, name), self._handle)
                except (ValueError, OSError):  # not the main thread, or unsupported
                    continue

    def run(self) -> int:
        """Keep the server running. Returns the last exit code it saw."""
        problems = self.policy.errors()
        if problems:
            for problem in problems:
                logger.error("supervisor: %s", problem)
            return 2
        if self.policy.mode == NEVER:
            # Nothing to supervise: run it once, exactly as before.
            child = self.spawn(self.argv)
            return self._wait_once(child)
        self.install_signals()
        delay = self.policy.delay_s
        while True:
            attempt = self.restarts + 1
            logger.info("supervisor: starting the server (attempt %d)", attempt)
            child = self.spawn(self.argv)
            code, why = self._watch(child)
            if self.stopping:
                logger.info("supervisor: stopped on request")
                return code
            if self.policy.mode == ON_FAILURE and code == 0:
                logger.info("supervisor: the server exited cleanly; not restarting")
                return 0
            self.restarts += 1
            if self.policy.max_restarts and self.restarts > self.policy.max_restarts:
                logger.error(
                    "supervisor: giving up after %d restart(s); last reason: %s",
                    self.policy.max_restarts,
                    why,
                )
                return code
            logger.warning(
                "supervisor: %s; restarting in %.0f s (restart %d)",
                why,
                delay,
                self.restarts,
            )
            if not self._sleep_until(delay):
                logger.info("supervisor: stopped while waiting to restart")
                return code
            delay = min(max(self.policy.max_backoff_s, self.policy.delay_s), max(delay * 2, 1.0))

    def _wait_once(self, child: Child) -> int:
        self.install_signals()
        try:
            return int(child.wait() or 0)
        except KeyboardInterrupt:  # pragma: no cover - interactive stop
            _stop(child, self.policy.stop_timeout_s)
            return 130

    def _watch(self, child: Child) -> tuple[int, str]:
        """Watch one child until it exits or stops answering."""
        next_check = self.clock() + self.policy.health_interval_s
        misses = 0
        while True:
            code = child.poll()
            if code is not None:
                return int(code), f"the server exited with code {code}"
            if self.stopping:
                _stop(child, self.policy.stop_timeout_s)
                return int(child.wait() or 0), "stopped on request"
            if not self.policy.watching:
                self.sleep_for(0.5)
                continue
            if self.clock() < next_check:
                self.sleep_for(min(0.5, max(0.05, next_check - self.clock())))
                continue
            next_check = self.clock() + self.policy.health_interval_s
            if self.check(self.policy.health_url, self.policy.health_timeout_s):
                misses = 0
                continue
            misses += 1
            logger.warning(
                "supervisor: %s did not answer (%d/%d)",
                self.policy.health_url,
                misses,
                self.policy.health_misses,
            )
            if misses >= self.policy.health_misses:
                _stop(child, self.policy.stop_timeout_s)
                return (
                    int(child.wait() or 0),
                    f"the server stopped answering {self.policy.health_url}",
                )


def supervise(policy: RestartPolicy, argv: list[str]) -> int:
    """The `server run --restart ...` entry point."""
    return Supervisor(policy=policy, argv=child_command(argv)).run()


__all__ = [
    "ALWAYS",
    "MODES",
    "NEVER",
    "ON_FAILURE",
    "RestartPolicy",
    "Supervisor",
    "child_command",
    "healthy",
    "supervise",
]

# Silence "unused" for os on platforms where signal handling is skipped.
_ = os
