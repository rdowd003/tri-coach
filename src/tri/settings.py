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

    # Notion (Phase 4 step 3). The token is an internal integration secret: it lives in .env,
    # is never logged and never printed. The database ids are not secret but are per-workspace,
    # so they're configured rather than hardcoded. The data source ids are optional — the client
    # discovers them from the database ids — and setting them saves one API call per run.
    notion_token: str = ""
    notion_sessions_db_id: str = ""
    notion_weeks_db_id: str = ""
    notion_sessions_ds_id: str = ""
    notion_weeks_ds_id: str = ""

    # Zwift (Phase 4 step 4). The one place the Zwift id lives; override with ZWIFT_WORKOUTS_DIR.
    zwift_workouts_dir: Path = Path("~/Documents/Zwift/Workouts/4808992")

    @property
    def notion_configured(self) -> bool:
        """True when sync can talk to Notion. False makes the Notion stages skip, not fail."""
        return bool(self.notion_token and self.notion_sessions_db_id and self.notion_weeks_db_id)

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
