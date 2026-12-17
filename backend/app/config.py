from __future__ import annotations

import os
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
RUNTIME_ROOT = Path(
    os.environ.get("QA_OS_RUNTIME_ROOT") or (ROOT / "runtime_data")
).expanduser().resolve()
PROJECTS_ROOT = RUNTIME_ROOT / "projects"
DATABASE_PATH = RUNTIME_ROOT / "pios.db"
DATABASE_URL = os.environ.get("QA_OS_DATABASE_URL") or (
    "sqlite:///" + DATABASE_PATH.as_posix()
)
AUTH_MODE = os.environ.get("AUTH_MODE", "local")
AI_PROVIDER = os.environ.get("QA_OS_AI_PROVIDER", "manual")
OLLAMA_BASE_URL = os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "qwen2.5:7b")
CLI_BINARY = os.environ.get("QA_OS_CLI_BINARY", "codex")
CLI_TIMEOUT_SECONDS = int(os.environ.get("QA_OS_CLI_TIMEOUT_SECONDS", "120"))
MAX_UPLOAD_BYTES = 20 * 1024 * 1024


def ensure_runtime_directories() -> None:
    RUNTIME_ROOT.mkdir(parents=True, exist_ok=True)
    PROJECTS_ROOT.mkdir(parents=True, exist_ok=True)
    (RUNTIME_ROOT / "logs").mkdir(parents=True, exist_ok=True)

