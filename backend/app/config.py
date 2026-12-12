"""Application configuration for Railwatch."""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    """Runtime settings loaded from environment variables."""

    app_name: str = "Railwatch Control Plane"
    app_version: str = "1.0.0"
    database_url: str = os.getenv(
        "RAILWATCH_DATABASE_URL",
        os.getenv("DATABASE_URL", "sqlite:///./railwatch.db"),
    )
    cors_origins: tuple[str, ...] = tuple(
        origin.strip()
        for origin in os.getenv(
            "RAILWATCH_CORS_ORIGINS",
            "http://localhost:5173,http://127.0.0.1:5173,http://localhost:3000,http://localhost:8080",
        ).split(",")
        if origin.strip()
    )
    seed_on_startup: bool = os.getenv("RAILWATCH_SEED_ON_STARTUP", "true").lower() in {
        "1",
        "true",
        "yes",
    }
    dora_lookback_days: int = int(os.getenv("RAILWATCH_DORA_LOOKBACK_DAYS", "30"))


def get_settings() -> Settings:
    """Return runtime settings."""
    return Settings()
