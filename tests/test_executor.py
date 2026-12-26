from __future__ import annotations

import os
import shlex
import signal
import sys
import threading
import time
from pathlib import Path

from wizards_pick.executor import CommandExecutor


def _python_command(source: str) -> str:
    return shlex.join([sys.executable, "-c", source])


def test_executor_captures_stdout_and_stderr():
    result = CommandExecutor(timeout=5).run(
        _python_command("import sys; print('out'); print('err', file=sys.stderr)")
    )
    assert result.exit_code == 0
    assert result.stdout == "out\n"
    assert result.stderr == "err\n"
    assert not result.timed_out
    assert not result.output_truncated


def test_executor_bounds_captured_output():
    result = CommandExecutor(timeout=5, output_limit=512).run(
        _python_command("import sys; sys.stdout.write('x' * 100_000); sys.stdout.flush()")
    )
    assert result.output_truncated
    assert len(result.stdout.encode()) <= 512
    assert "output truncated" in result.stderr


def test_executor_timeout_returns_promptly():
    started = time.monotonic()
    result = CommandExecutor(timeout=1).run(_python_command("import time; time.sleep(30)"))
    elapsed = time.monotonic() - started
    assert result.timed_out
    assert result.exit_code is None
    assert elapsed < 4


def test_executor_timeout_stops_descendants():
    if not (sys.platform.startswith("linux") and os.path.isdir("/proc")):
        return
    source = (
        "import subprocess, sys, time; "
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)']); "
        "print(child.pid, flush=True); time.sleep(30)"
    )
    result = CommandExecutor(timeout=1).run(_python_command(source))
    child_pid = int(result.stdout.strip())

    deadline = time.monotonic() + 2
    while _linux_process_is_running(child_pid) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not _linux_process_is_running(child_pid)


def test_interrupt_stops_the_command_and_keeps_its_output():
    interrupt = threading.Timer(0.5, os.kill, (os.getpid(), signal.SIGINT))
    interrupt.start()
    result = CommandExecutor(timeout=20).run("echo $$; sleep 20")
    assert result.status == "interrupted"
    assert not _linux_process_is_running(int(result.stdout))


def test_second_interrupt_keeps_the_result():
    for delay in (0.5, 0.9):
        threading.Timer(delay, os.kill, (os.getpid(), signal.SIGINT)).start()
    result = CommandExecutor(timeout=20).run("trap '' TERM; echo kept; sleep 20")
    assert result.status == "interrupted"
    assert result.stdout == "kept\n"


def test_detached_descendant_does_not_outlast_the_timeout():
    started = time.monotonic()
    result = CommandExecutor(timeout=1).run("setsid sleep 5 & echo started")
    assert result.stdout == "started\n"
    assert time.monotonic() - started < 3


def test_command_cannot_read_operator_input():
    assert CommandExecutor(timeout=5).run("readlink /proc/self/fd/0").stdout == "/dev/null\n"


def _linux_process_is_running(pid: int) -> bool:
    try:
        state = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8").split()[2]
    except FileNotFoundError:
        return False
    return state != "Z"
