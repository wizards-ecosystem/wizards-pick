from __future__ import annotations

import os
import signal
import subprocess
import threading
import time

from .models import CommandResult, utc_now


class CommandStartError(Exception):
    pass


class CommandExecutor:
    def __init__(self, timeout: int = 300, output_limit: int = 1_000_000):
        self.timeout = timeout
        self.output_limit = output_limit

    def run(self, command: str) -> CommandResult:
        started_at = utc_now()
        collector = _OutputCollector(self.output_limit)
        readers: list[threading.Thread] = []
        timed_out = interrupted = False
        try:
            process = subprocess.Popen(
                command,
                shell=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                bufsize=0,
                start_new_session=os.name == "posix",
            )
        except (OSError, ValueError) as exc:
            raise CommandStartError(str(exc)) from exc
        try:
            deadline = time.monotonic() + self.timeout
            for pipe, stream in ((process.stdout, "stdout"), (process.stderr, "stderr")):
                reader = threading.Thread(
                    target=_drain, args=(pipe, collector, stream), daemon=True
                )
                reader.start()
                readers.append(reader)
            while process.poll() is None and not collector.limit_reached.wait(timeout=0.05):
                if time.monotonic() >= deadline:
                    timed_out = True
                    break
        except KeyboardInterrupt:
            interrupted = True

        stopped = True
        if process.poll() is None:
            interrupted = _stop(process) or interrupted
            stopped = _signal_tree(process, force=True) and process.poll() is not None
        interrupted = _join(readers) or interrupted
        if any(reader.is_alive() for reader in readers):
            stopped = _signal_tree(process, force=True)
            interrupted = _join(readers) or interrupted
            stopped = stopped and not any(reader.is_alive() for reader in readers)

        stdout, stderr = collector.text()
        if not stopped:
            stderr += "\n[Pick could not stop every process; the command may still be running]\n"
        return CommandResult(
            command=command,
            exit_code=None if timed_out or interrupted else process.returncode,
            stdout=stdout,
            stderr=stderr,
            started_at=started_at,
            completed_at=utc_now(),
            timed_out=timed_out,
            output_truncated=collector.truncated,
            interrupted=interrupted,
        )


class _OutputCollector:
    def __init__(self, limit: int):
        if limit < 1:
            raise ValueError("output_limit must be at least 1 byte")
        self.limit = limit
        self.used = 0
        self.stdout = bytearray()
        self.stderr = bytearray()
        self.truncated = False
        self.lock = threading.Lock()
        self.limit_reached = threading.Event()

    def add(self, stream: str, chunk: bytes) -> None:
        with self.lock:
            remaining = self.limit - self.used
            kept = chunk[:remaining]
            getattr(self, stream).extend(kept)
            self.used += len(kept)
            if len(kept) < len(chunk):
                self.truncated = True
                self.limit_reached.set()

    def text(self) -> tuple[str, str]:
        with self.lock:
            stdout = self.stdout.decode("utf-8", errors="replace")
            stderr = self.stderr.decode("utf-8", errors="replace")
        if self.truncated:
            stderr += "\n[output truncated: command exceeded capture limit]\n"
        return stdout, stderr


def _drain(pipe, collector: _OutputCollector, stream: str) -> None:
    with pipe:
        while chunk := pipe.read(65_536):
            collector.add(stream, chunk)


def _join(readers: list[threading.Thread]) -> bool:
    try:
        for reader in readers:
            reader.join(timeout=0.2)
    except KeyboardInterrupt:
        return True
    return False


def _stop(process: subprocess.Popen) -> bool:
    interrupted = False
    for force in (False, True):
        _signal_tree(process, force=force)
        try:
            process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            pass
        except KeyboardInterrupt:
            interrupted = True
    return interrupted


def _signal_tree(process: subprocess.Popen, *, force: bool = False) -> bool:
    if os.name == "posix":
        try:
            os.killpg(process.pid, signal.SIGKILL if force else signal.SIGTERM)
        except ProcessLookupError:
            return True
        except PermissionError:
            return False
    elif force:
        process.kill()
    else:
        process.terminate()
    return True
