"""Settings, read from environment variables and .env."""

from datetime import date, datetime, time
from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_ignore_empty=True, extra="ignore")

    llm_base_url: str = "https://openrouter.ai/api/v1"
    llm_api_key: SecretStr | None = None
    llm_model: str | None = None
    llm_backup_models: str = ""  # separated by commas, tried in this order
    mock_epic_url: str = "http://127.0.0.1:8001"
    chroma_path: Path = Path("./chroma_data")
    asha_db_path: Path = Path("./asha.sqlite")  # Asha's own data. Mock Epic has its own file
    staff_password: SecretStr | None = None  # for the demo staff account
    asha_today: date | None = None
    mock_latency_ms: int = Field(default=0, ge=0)
    mock_error_rate: float = Field(default=0, ge=0, le=1)

    def today(self) -> date:
        return self.asha_today or date.today()

    def now(self) -> datetime:
        """Clinic time. A fixed "today" counts from midnight."""
        return datetime.combine(self.asha_today, time()) if self.asha_today else datetime.now()


@lru_cache
def get_settings() -> Settings:
    return Settings()
