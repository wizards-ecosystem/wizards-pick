from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import replace

import pytest

from wizards_pick import __version__, cli
from wizards_pick.executor import CommandExecutor
from wizards_pick.llm import LLMClient
from wizards_pick.models import CommandResult, ExecutionMode, Scope
from wizards_pick.storage import Storage


class _RecordingExecutor(CommandExecutor):
    def __init__(self):
        super().__init__()
        self.commands: list[str] = []

    def run(self, command: str) -> CommandResult:
        self.commands.append(command)
        return CommandResult(
            command=command,
            exit_code=0,
            stdout="ok",
            stderr="",
            started_at="t0",
            completed_at="t1",
        )


def test_automated_mode_executes_model_proposal(storage: Storage, monkeypatch):
    session = storage.create_session("automated", ExecutionMode.AUTOMATED, Scope())
    executor = _RecordingExecutor()
    monkeypatch.setattr(cli, "display_proposal", lambda proposal: None)
    response = '```json\n{"type":"command_proposal","commands":["printf ok"]}\n```'

    cli.process_model_response(storage, session, executor, response)

    assert executor.commands == ["printf ok"]
    assert storage.list_command_runs(session.id)[0]["status"] == "exit_0"


def test_interrupted_command_is_recorded_and_stops_the_rest(storage: Storage, monkeypatch):
    session = storage.create_session("interrupt", ExecutionMode.AUTOMATED, Scope())
    executor = _RecordingExecutor()
    run = executor.run
    monkeypatch.setattr(executor, "run", lambda command: replace(run(command), interrupted=True))
    response = '```json\n{"type":"command_proposal","commands":["first","second"]}\n```'

    cli.process_model_response(storage, session, executor, response)

    assert executor.commands == ["first"]
    assert [run["status"] for run in storage.list_command_runs(session.id)] == ["interrupted"]


def test_command_pick_may_not_signal_is_recorded_as_possibly_running(storage: Storage, monkeypatch):
    def deny(pid: int, signum: int) -> None:
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(os, "killpg", deny)
    session = storage.create_session("privileged", ExecutionMode.MANUAL, Scope())
    executor = CommandExecutor(timeout=1)

    cli.handle_command("/exec sleep 5", storage, session, executor, LLMClient())

    run = storage.list_command_runs(session.id)[0]
    assert run["status"] == "timeout"
    assert "may still be running" in run["result"]["stderr"]


def test_report_slug_cannot_escape_report_directory():
    assert cli._report_slug("../../ Client / Root") == "client-root"
    assert cli._report_slug("...") == "session"


def test_operator_can_set_long_positive_timeout(storage: Storage):
    session = storage.create_session("timeout", ExecutionMode.MANUAL, Scope())
    executor = CommandExecutor()
    cli._handle_timeout("7200", storage, session, executor)
    assert executor.timeout == 7200


def test_version_flag_does_not_initialize_storage(capsys, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit) as exc:
        cli.main(["--version"])
    assert exc.value.code == 0
    assert f"wizards-pick {__version__}" in capsys.readouterr().out
    assert not (tmp_path / ".wizards-pick").exists()


def _run_pick(data_dir, stdin: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "wizards_pick", *args],
        input=stdin,
        capture_output=True,
        env={**os.environ, "WIZARDS_PICK_DATA_DIR": str(data_dir)},
        text=True,
    )


def test_unusable_database_is_reported(tmp_path):
    (tmp_path / "sessions.sqlite").write_text("not a database " * 100)
    result = _run_pick(tmp_path, "")
    assert result.returncode == 1
    assert "file is not a database" in result.stderr
    assert "Traceback" not in result.stderr


def test_input_ending_during_setup_is_reported(tmp_path):
    result = _run_pick(tmp_path, "name\n", "--new")
    assert result.returncode == 1
    assert "Input ended" in result.stderr
    assert "Traceback" not in result.stderr


def test_session_survives_unwritable_report_and_resumes(tmp_path):
    Storage(tmp_path / "sessions.sqlite").create_session("a[/b]", ExecutionMode.MANUAL, Scope())
    result = _run_pick(tmp_path, "y\n/report /\n/report ~nosuchuser/r.md\n/timeout\n/exit\n")
    assert result.returncode == 0
    assert result.stdout.count("Report not written") == 2
    assert "Current command timeout" in result.stdout
