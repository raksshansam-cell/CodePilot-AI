"""Application configuration for CodePilot AI."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables or .env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # AI Providers
    codepilot_default_provider: Literal["groq", "gemini"] = "groq"
    codepilot_enable_fallback: bool = True
    codepilot_groq_model: str = "openai/gpt-oss-20b"
    codepilot_gemini_model: str = "gemini-3.5-flash-lite"

    groq_api_key: str = ""
    gemini_api_key: str = ""

    # Server & Storage
    codepilot_host: str = "127.0.0.1"
    codepilot_port: int = 8000
    codepilot_db_path: str = "data/codepilot.db"

    # Execution Safety
    codepilot_max_iterations: int = 12
    codepilot_docker_image: str = "codepilot-sandbox:py312"
    codepilot_docker_timeout_seconds: int = 60
    codepilot_docker_memory_limit: str = "512m"
    codepilot_docker_cpu_limit: float = 1.0

    @property
    def db_path(self) -> Path:
        raw = Path(self.codepilot_db_path)
        if raw.is_absolute():
            return raw
        return PROJECT_ROOT / raw


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
