from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest


def test_project_data_dir_defaults_to_current_working_directory(tmp_path) -> None:
    env = os.environ.copy()
    env.pop("WIZARDS_PICK_DATA_DIR", None)
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "from wizards_pick.paths import DATA_DIR; print(DATA_DIR)",
        ],
        check=True,
        capture_output=True,
        cwd=tmp_path,
        env=env,
        text=True,
    )
    assert result.stdout.strip() == str(tmp_path / ".wizards-pick")


def test_branded_environment_overrides() -> None:
    env = os.environ.copy()
    env.update(
        {
            "WIZARDS_PICK_MODEL": "test-model",
            "WIZARDS_PICK_URL": "http://127.0.0.1:4242/custom",
            "WIZARDS_PICK_CONTEXT_TOKENS": "4096",
            "WIZARDS_PICK_RESPONSE_TOKENS": "512",
        }
    )
    script = """
import json
from wizards_pick import paths

print(json.dumps({
    "model": paths.MODEL,
    "url": paths.MODEL_URL,
    "context": paths.CONTEXT_WINDOW_TOKENS,
    "response": paths.RESPONSE_RESERVE_TOKENS,
}))
"""

    result = subprocess.run(
        [sys.executable, "-c", script],
        check=True,
        capture_output=True,
        env=env,
        text=True,
    )

    assert json.loads(result.stdout) == {
        "model": "test-model",
        "url": "http://127.0.0.1:4242/custom",
        "context": 4096,
        "response": 512,
    }


def test_response_reserve_cannot_exceed_context_window() -> None:
    env = os.environ.copy()
    env.update(
        {
            "WIZARDS_PICK_CONTEXT_TOKENS": "100",
            "WIZARDS_PICK_RESPONSE_TOKENS": "500",
        }
    )
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "from wizards_pick.paths import RESPONSE_RESERVE_TOKENS; print(RESPONSE_RESERVE_TOKENS)",
        ],
        check=True,
        capture_output=True,
        env=env,
        text=True,
    )
    assert result.stdout.strip() == "99"


@pytest.mark.parametrize(
    ("name", "value", "message"),
    [
        ("WIZARDS_PICK_CONTEXT_TOKENS", "32k", "must be a positive integer"),
        ("WIZARDS_PICK_DATA_DIR", "~nosuchuser/x", "Cannot locate session data"),
    ],
)
def test_invalid_setting_is_reported(name: str, value: str, message: str) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "wizards_pick", "--version"],
        capture_output=True,
        env={**os.environ, name: value},
        text=True,
    )
    assert result.returncode == 1
    assert message in result.stderr
    assert "Traceback" not in result.stderr
