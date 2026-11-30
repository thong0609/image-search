import logging
import os
from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="IMAGE_SEARCH_", env_file=".env", extra="ignore")
    database_url: SecretStr = SecretStr(
        "postgresql+psycopg://image_search:change-me@localhost:5432/image_search"
    )
    qdrant_url: str = "http://localhost:6333"
    qdrant_write_timeout: float = Field(default=60, gt=0, allow_inf_nan=False)
    # Images downloaded at once during CSV import (each may hold a decoded image in RAM).
    import_download_workers: int = Field(default=8, ge=1, le=32)
    storage_root: Path = Path("var/objects")
    log_level: str = "INFO"
    preload_search: bool = True
    auth_private_key: Path = Path("var/auth/private.pem")
    auth_cookie_secure: bool = False
    auth_origins: list[str] = ["http://127.0.0.1:3000", "http://localhost:3000"]


def configure_logging(level: str) -> None:
    logging.basicConfig(
        level=level.upper(), format="%(asctime)s %(levelname)s %(name)s %(message)s"
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()


_settings_cache = {}


def current_settings(cls):
    """Settings instance reused until its environment variables or .env file change."""
    env_file = Path(cls.model_config.get("env_file") or "")
    try:
        mtime = env_file.stat().st_mtime_ns if env_file.name else None
    except OSError:
        mtime = None
    # Whole environment: fields may use aliases outside the prefix (e.g. OPENAI_API_KEY).
    environ = tuple(sorted(os.environ.items()))
    key = (cls, mtime, environ, Path.cwd())
    found = _settings_cache.get(key)
    if found is None:
        found = _settings_cache[key] = cls()
        if len(_settings_cache) > 64:
            _settings_cache.pop(next(iter(_settings_cache)))
    return found
