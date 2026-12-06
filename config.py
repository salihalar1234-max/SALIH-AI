from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parent.parent


def _load_env_file() -> None:
    """Load simple KEY=VALUE entries from the project .env without extra dependencies."""
    env_file = ROOT_DIR / ".env"
    if not env_file.exists():
        return
    for raw_line in env_file.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


_load_env_file()


def _resolve_path(value: str, fallback: str) -> Path:
    path = Path(value or fallback).expanduser()
    return path if path.is_absolute() else ROOT_DIR / path


@dataclass(frozen=True)
class Settings:
    host: str = os.getenv("HOST", "127.0.0.1")
    port: int = int(os.getenv("PORT", "8000"))
    ollama_base_url: str = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
    ollama_timeout_seconds: float = float(os.getenv("OLLAMA_TIMEOUT_SECONDS", "180"))
    database_path: Path = _resolve_path(os.getenv("DATABASE_PATH", "data/salih_ai.db"), "data/salih_ai.db")
    workspace_path: Path = _resolve_path(os.getenv("WORKSPACE_PATH", "data/workspaces"), "data/workspaces")
    user_data_path: Path = _resolve_path(os.getenv("USER_DATA_PATH", "data/users"), "data/users")
    accounts_path: Path = _resolve_path(os.getenv("ACCOUNTS_PATH", "data/accounts.sqlite3"), "data/accounts.sqlite3")
    sync_vault_path: Path = _resolve_path(os.getenv("SYNC_VAULT_PATH", "data/sync_vault.sqlite3"), "data/sync_vault.sqlite3")
    max_message_chars: int = int(os.getenv("MAX_MESSAGE_CHARS", "12000"))
    research_max_results: int = int(os.getenv("RESEARCH_MAX_RESULTS", "6"))
    whisper_model_size: str = os.getenv("WHISPER_MODEL_SIZE", "tiny")
    whisper_device: str = os.getenv("WHISPER_DEVICE", "cpu")
    whisper_compute_type: str = os.getenv("WHISPER_COMPUTE_TYPE", "int8")
    # Authentication is mandatory in v1.2; retain the field for main.py compatibility.
    auth_enabled: bool = True


settings = Settings()
settings.database_path.parent.mkdir(parents=True, exist_ok=True)
settings.workspace_path.mkdir(parents=True, exist_ok=True)
settings.user_data_path.mkdir(parents=True, exist_ok=True)
settings.accounts_path.parent.mkdir(parents=True, exist_ok=True)
settings.sync_vault_path.parent.mkdir(parents=True, exist_ok=True)
