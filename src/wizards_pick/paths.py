from __future__ import annotations

import os
from pathlib import Path


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None:
        return default
    if not raw.isdecimal() or int(raw) < 1:
        raise SystemExit(f"{name} must be a positive integer, not {raw!r}")
    return int(raw)


def _data_dir() -> Path:
    raw = os.environ.get("WIZARDS_PICK_DATA_DIR") or ".wizards-pick"
    try:
        return Path(raw).expanduser().resolve()
    except (OSError, RuntimeError) as exc:
        raise SystemExit(f"Cannot locate session data in {raw!r}: {exc}") from exc


DATA_DIR = _data_dir()
DB_PATH = DATA_DIR / "sessions.sqlite"
REPORTS_DIR = DATA_DIR / "reports"

MODEL = os.environ.get("WIZARDS_PICK_MODEL", "deephat")
MODEL_URL = os.environ.get(
    "WIZARDS_PICK_URL",
    f"http://{os.environ.get('WIZARDS_PICK_OLLAMA_HOST', '127.0.0.1:11435')}/v1/chat/completions",
)

# Defaults match num_ctx and num_predict in scripts/DeepHat.Modelfile.
CONTEXT_WINDOW_TOKENS = _env_int("WIZARDS_PICK_CONTEXT_TOKENS", 32768)
RESPONSE_RESERVE_TOKENS = min(
    _env_int("WIZARDS_PICK_RESPONSE_TOKENS", 2048), max(1, CONTEXT_WINDOW_TOKENS - 1)
)
