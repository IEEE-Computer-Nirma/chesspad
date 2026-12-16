"""Application configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    """Immutable runtime configuration for the chess matchup server."""

    app_title: str = "ArenaChess Matchup API"
    app_version: str = "1.0.0"
    host: str = os.getenv("HOST", "0.0.0.0")
    port: int = int(os.getenv("PORT", "7860"))
    db_path: Path = Path(os.getenv("CHESS_DB_PATH", "data/matches.db"))
    default_initial_ms: int = 300_000
    default_increment_ms: int = 3_000
    max_initial_ms: int = 86_400_000  # 24 hours
    max_increment_ms: int = 300_000   # 5 minutes
    max_long_poll_timeout: float = 30.0
    max_active_matches: int = int(os.getenv("MAX_ACTIVE_MATCHES", "500"))
    admin_api_key: str = os.getenv("ADMIN_API_KEY", "").strip()
    registration_open: bool = os.getenv("REGISTRATION_OPEN", "true").strip().lower() in ("1", "true", "yes")
    default_first_move_timeout_ms: int = int(os.getenv("FIRST_MOVE_TIMEOUT_MS", "150000"))  # 2.5 min
    hf_token: str = os.getenv("HF_TOKEN", "").strip()
    hf_dataset_repo: str = os.getenv("HF_DATASET_REPO", "ieee-cs-nu/chesspad_dataset").strip()
    cors_origins: tuple[str, ...] = tuple(
        origin.strip()
        for origin in os.getenv("CORS_ORIGINS", "*").split(",")
        if origin.strip()
    )


settings = Settings()
