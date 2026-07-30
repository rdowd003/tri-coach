"""Application settings, loaded from environment / .env file."""

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Centralized settings. Read once at startup, passed where needed."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Garmin
    garmin_email: str
    garmin_password: str
    garmin_tokens_dir: Path = Path("./data/tokens")

    # Postgres
    postgres_user: str = "tri"
    postgres_password: str = "tri_local_dev"
    postgres_db: str = "tri_coach"
    postgres_host: str = "localhost"
    postgres_port: int = 5432

    # Logging
    log_level: str = "INFO"

    # Google Calendar (Phase 2). Secrets gitignored; never committed.
    google_client_secret_path: Path = Path("./config/google_client_secret.json")
    google_token_path: Path = Path("./config/google_token.json")
    google_calendars_path: Path = Path("./config/google_calendars.json")

    @property
    def database_url(self) -> str:
        """SQLAlchemy connection string."""
        return (
            f"postgresql+psycopg://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )


_settings: Settings | None = None


def get_settings() -> Settings:
    """Get the settings singleton. Cached after first call."""
    global _settings
    if _settings is None:
        _settings = Settings()
        _settings.garmin_tokens_dir.mkdir(parents=True, exist_ok=True)
    return _settings
