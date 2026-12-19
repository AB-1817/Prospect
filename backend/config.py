from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env", env_file_encoding="utf-8", extra="ignore"
    )

    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.0-flash"
    database_url: str = f"sqlite:///{BASE_DIR / 'prospect.db'}"
    storage_dir: Path = BASE_DIR / "storage"
    default_reviewer: str = "Reviewer"

    #: Where the browser app is served from. A comma-separated list in the
    #: environment; the two defaults are the Vite dev server.
    cors_origins_raw: str = "http://localhost:5173,http://127.0.0.1:5173"

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.cors_origins_raw.split(",") if o.strip()]

    @property
    def sources_dir(self) -> Path:
        return BASE_DIR / "data" / "sources"


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    s.storage_dir.mkdir(parents=True, exist_ok=True)
    return s


settings = get_settings()
