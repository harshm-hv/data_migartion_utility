"""Application configuration loaded from environment variables."""

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ROOT_ENV_FILE = PROJECT_ROOT / ".env"


class Settings(BaseSettings):
    """Runtime settings for the FastAPI backend and Odoo 19 integration."""

    model_config = SettingsConfigDict(
        env_file=(ROOT_ENV_FILE, ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    APP_ENV: str = "development"
    UPLOAD_DIR: Path = Path("backend/uploads")
    MAX_UPLOAD_SIZE: int = Field(default=10 * 1024 * 1024, gt=0)
    DATABASE_URL: str = "sqlite:///./backend/import_utility.db"

    ODOO_URL: str = ""
    ODOO_DB: str = ""
    ODOO_API_KEY: str = ""
    ODOO_TIMEOUT_SECONDS: float = Field(default=30.0, gt=0)
    IMPORT_BATCH_SIZE: int = Field(default=20, gt=0, le=500)

    @property
    def missing_odoo_config(self) -> list[str]:
        """Return names of required Odoo settings that are empty."""
        missing: list[str] = []
        if not self.ODOO_URL.strip():
            missing.append("ODOO_URL")
        if not self.ODOO_DB.strip():
            missing.append("ODOO_DB")
        if not self.ODOO_API_KEY.strip():
            missing.append("ODOO_API_KEY")
        return missing

    @property
    def is_odoo_configured(self) -> bool:
        """Return True when all required Odoo connection settings are present."""
        return len(self.missing_odoo_config) == 0


@lru_cache(maxsize=4)
def _load_settings(_env_mtime_ns: int) -> Settings:
    """Load Settings keyed by root .env modification timestamp."""
    return Settings()


def get_settings() -> Settings:
    """Return Settings, automatically reloading if root .env changes."""
    try:
        mtime_ns = ROOT_ENV_FILE.stat().st_mtime_ns
    except OSError:
        mtime_ns = 0
    return _load_settings(mtime_ns)
