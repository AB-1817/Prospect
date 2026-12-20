from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env", env_file_encoding="utf-8", extra="ignore"
    )

    gemini_api_key: str = ""
    #: The first reader. Google retires model ids, so this is a name the API
    #: answers to today rather than a family: check /api/health after a bump.
    gemini_model: str = "gemini-3.8-flash"
    #: Used to re-read critical fields when no second provider is configured.
    #: A different model of the same family is weaker evidence than a
    #: different maker, which is why Groq is preferred for this when present.
    gemini_second_model: str = "gemini-3.5-flash"
    database_url: str = f"sqlite:///{BASE_DIR / 'prospect.db'}"
    storage_dir: Path = BASE_DIR / "storage"
    #: Groq serves open models. When its key is set it is preferred, and its
    #: second model gives the independent second reading of critical fields.
    groq_api_key: str = ""
    groq_model: str = "openai/gpt-oss-120b"
    groq_second_model: str = "qwen/qwen3.8-27b"
    #: The free tier gives this model 1,000 output tokens a minute, and a
    #: request above its ceiling is refused rather than queued.
    groq_second_reply_tokens: int = 900

    #: Let anyone choose a role from the front page, with no password.
    #: This is for showing the system, not for running it: the audit trail
    #: then records which role acted but cannot show who the person was.
    #: Turn it off and the password form returns.
    #:
    #: **Off unless switched on.** It was on by default once, and a default
    #: is inherited by every deployment that does not think about it: the
    #: hosted API bakes the case documents into the image, so anyone who
    #: found the URL could choose `reviewer` and read the confidential
    #: exposure position. A door with no password is a reasonable thing to
    #: open on a laptop in front of a room, and never a reasonable thing to
    #: leave open on the internet, so it is opened by hand -- DEMO_ROLES=true
    #: -- on the machine doing the showing.
    demo_roles: bool = False

    #: Which provider reads first: "groq" or "gemini". The other stands
    #: behind it when it has a key, and is skipped when it has none. This is
    #: a setting rather than a rule in the code because which provider is
    #: usable changes with whose free allowance is intact today.
    reader: str = "groq"
    default_reviewer: str = "Reviewer"
    session_hours: int = 8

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
