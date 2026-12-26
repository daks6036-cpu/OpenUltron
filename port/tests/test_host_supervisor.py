"""Keeping the server up: restart on exit, restart when it stops answering.

Time and processes are faked, so the whole policy is checked in milliseconds.
"""

from __future__ import annotations

import subprocess

import pytest

from ultron_unix.host import supervisor as sup


class FakeChild:
    """A child that exits, hangs, or stops answering, on a script."""

    def __init__(self, script: list[str], pid: int = 4242) -> None:
        self.script = list(script)
        self.pid = pid
        self.terminated = 0
        self.killed = 0
        self.exit_code: int | None = None
        self._waiting = False

    def poll(self) -> int | None:
        if self.exit_code is not None:
            return self.exit_code
        if not self.script:
            return None  # hangs forever
        step = self.script.pop(0)
        if step.startswith("exit"):
            self.exit_code = int(step.split()[1])
            return self.exit_code
        return None

    def terminate(self) -> None:
        self.terminated += 1
        self.exit_code = -15

    def wait(self, timeout: float | None = None) -> int:
        self._waiting = True
        if self.exit_code is None:
            self.poll()  # a scripted "exit N" resolves here, as a real child would
        self.exit_code = self.exit_code if self.exit_code is not None else -15
        return self.exit_code

    def kill(self) -> None:
        self.killed += 1
        self.exit_code = -9


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += max(seconds, 0.001)


def make(script: list[str], policy: sup.RestartPolicy, answers: list[bool] | None = None):
    """A supervisor over fake children, with a fake clock and health answers."""
    clock = Clock()
    children: list[FakeChild] = []
    checks: list[str] = []

    def spawn(argv: list[str]) -> FakeChild:
        child = FakeChild(script.pop(0) if script else ["hang"], pid=1000 + len(children))
        children.append(child)
        return child

    def check(url: str, timeout: float) -> bool:
        checks.append(url)
        return answers.pop(0) if answers else True

    runner = sup.Supervisor(
        policy=policy,
        argv=["server", "run"],
        spawn=spawn,
        sleep_for=clock.sleep,
        check=check,
        clock=clock,
    )
    return runner, children, checks, clock


def test_child_command_runs_the_same_server():
    command = sup.child_command(["server", "run", "--port", "8000"])
    assert command[1:3] == ["-m", "ultron_unix.entry"]
    assert command[-2:] == ["--port", "8000"]


def test_policy_validation_names_the_problem():
    assert sup.RestartPolicy(mode="sometimes").errors()
    assert sup.RestartPolicy(delay_s=-1).errors()
    assert sup.RestartPolicy(health_misses=0).errors()
    assert sup.RestartPolicy().errors() == []


def test_never_mode_runs_once_and_returns_its_code():
    runner, children, _checks, _clock = make(
        [["exit 0"]], sup.RestartPolicy(mode=sup.NEVER)
    )
    assert runner.run() == 0
    assert len(children) == 1
    assert children[0].terminated == 0, "no signals were installed on the child"


def test_on_failure_restarts_a_crash_with_backoff():
    runner, children, _checks, clock = make(
        [["exit 2"], ["exit 2"], ["exit 0"]],
        sup.RestartPolicy(mode=sup.ON_FAILURE, delay_s=3, max_backoff_s=60),
    )
    assert runner.run() == 0
    assert len(children) == 3
    assert clock.now >= 3 + 6, "the wait doubles between restarts"


def test_on_failure_lets_a_clean_exit_stay_down():
    runner, children, _checks, _clock = make(
        [["exit 0"]], sup.RestartPolicy(mode=sup.ON_FAILURE)
    )
    assert runner.run() == 0
    assert len(children) == 1


def test_always_restarts_even_after_a_clean_exit():
    runner, children, _checks, _clock = make(
        [["exit 0"], ["exit 0"]],
        sup.RestartPolicy(mode=sup.ALWAYS, delay_s=1, max_restarts=0),
    )

    def spawn_counting(argv):
        if len(children) == 1:  # the replacement is up: ask it to stop
            runner.stopping = True
        child = FakeChild(["exit 0"], pid=1000 + len(children))
        children.append(child)
        return child

    runner.spawn = spawn_counting
    assert runner.run() == 0
    assert len(children) == 2


def test_max_restarts_gives_up_and_says_why():
    runner, children, _checks, _clock = make(
        [["exit 3"], ["exit 3"], ["exit 3"]],
        sup.RestartPolicy(mode=sup.ALWAYS, delay_s=1, max_restarts=2),
    )
    assert runner.run() == 3
    assert len(children) == 3, "one start plus two restarts"


def test_a_live_process_that_stops_answering_is_restarted():
    runner, children, checks, _clock = make(
        [["hang"], ["hang"]],
        sup.RestartPolicy(
            mode=sup.ALWAYS,
            health_url="http://127.0.0.1:8000/healthz",
            health_interval_s=10,
            health_misses=2,
            delay_s=1,
        ),
        answers=[False, False, True, True, True, True, True, True],
    )

    def spawn_then_stop(argv):
        if children:
            runner.stopping = True
        child = FakeChild(["hang"], pid=1000 + len(children))
        children.append(child)
        return child

    runner.spawn = spawn_then_stop
    runner.run()
    assert children[0].terminated == 1
    assert len(children) == 2, "a second child was started after the wedge"
    assert checks[0] == "http://127.0.0.1:8000/healthz"


def test_a_healthy_server_is_left_alone():
    runner, children, checks, _clock = make(
        [["hang"]],
        sup.RestartPolicy(
            mode=sup.ALWAYS,
            health_url="http://127.0.0.1:8000/healthz",
            health_interval_s=10,
            health_misses=3,
        ),
    )

    def stop_after_checks(argv):
        child = FakeChild(["hang"], pid=1000)
        children.append(child)

        original = runner.check

        def check(url, timeout):
            if len(checks) >= 5:
                runner.stopping = True
            return original(url, timeout)

        runner.check = check
        return child

    runner.spawn = stop_after_checks
    runner.run()
    assert len(children) == 1
    assert children[0].terminated == 1, "stopping on request still stops the child"


def test_a_sigterm_makes_the_supervisor_stop_the_child():
    runner, children, _checks, _clock = make(
        [["hang"]], sup.RestartPolicy(mode=sup.ALWAYS, delay_s=1)
    )
    runner.stopping = True
    assert runner.run() == -15
    assert children[0].terminated == 1


def test_the_health_check_reports_a_dead_url(monkeypatch):
    def boom(*args, **kwargs):
        raise OSError("connection refused")

    monkeypatch.setattr(sup.urllib.request, "urlopen", boom)
    assert sup.healthy("http://127.0.0.1:1/healthz", timeout=0.1) is False


def test_the_health_check_accepts_a_200(monkeypatch):
    class Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(sup.urllib.request, "urlopen", lambda *a, **k: Response())
    assert sup.healthy("http://127.0.0.1:8000/healthz") is True


def test_stop_escalates_to_kill_when_terminate_is_ignored(monkeypatch):
    child = FakeChild(["hang"])

    def stubborn(timeout: float | None = None) -> int:
        if child.killed:
            return -9
        raise subprocess.TimeoutExpired("ultron", timeout or 0)

    child.wait = stubborn  # type: ignore[method-assign]
    sup._stop(child, timeout=0.01)
    assert child.terminated == 1
    assert child.killed == 1


@pytest.mark.parametrize("mode", sup.MODES)
def test_every_mode_is_accepted(mode):
    assert sup.RestartPolicy(mode=mode).errors() == []
