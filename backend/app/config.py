"""Runtime configuration, read from environment variables only (no secrets in the repo)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    database_path: str = field(default_factory=lambda: os.getenv("DATABASE_PATH", "/data/assetdesk.db"))
    csv_path: str = field(
        default_factory=lambda: os.getenv(
            "CSV_PATH", str(Path(__file__).resolve().parent.parent / "data" / "devices.csv")
        )
    )
    # "mock" (default, no key needed) or "remote" (OpenAI-compatible endpoint)
    ai_mode: str = field(default_factory=lambda: os.getenv("AI_MODE", "mock").strip().lower())
    llm_api_key: str = field(default_factory=lambda: os.getenv("LLM_API_KEY", ""))
    llm_api_url: str = field(
        default_factory=lambda: os.getenv("LLM_API_URL", "https://api.openai.com/v1/chat/completions")
    )
    llm_model: str = field(default_factory=lambda: os.getenv("LLM_MODEL", "gpt-4o-mini"))
    llm_timeout_seconds: int = field(default_factory=lambda: _int("LLM_TIMEOUT_SECONDS", 20))
    llm_max_retries: int = field(default_factory=lambda: _int("LLM_MAX_RETRIES", 1))
    ai_workers: int = field(default_factory=lambda: _int("AI_WORKERS", 4))
    import_on_startup: bool = field(
        default_factory=lambda: os.getenv("IMPORT_ON_STARTUP", "true").lower() in {"1", "true", "yes"}
    )
