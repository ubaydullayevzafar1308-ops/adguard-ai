"""Настройки из переменных окружения (pydantic-settings).

Все секреты — только из env (раздел 10 ТЗ). Значения по умолчанию совпадают с
`.env.example` и годятся только для локальной разработки: при их использовании
в лог пишется предупреждение.
"""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

log = logging.getLogger(__name__)

DEV_DEFAULT_SECRETS = {"change-me-inspector", "change-me-admin", "change-me-long-random"}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # --- раздел 5 ТЗ (.env.example)
    database_url: str = "postgresql+asyncpg://kuzatuv:kuzatuv@localhost:5432/kuzatuv"
    blob_dir: Path = Path("/data/blobs")
    api_token_inspector: SecretStr = SecretStr("change-me-inspector")
    api_token_admin: SecretStr = SecretStr("change-me-admin")
    phone_hmac_secret: SecretStr = SecretStr("change-me-long-random")
    poll_hot_minutes: int = Field(15, ge=1)
    poll_cold_minutes: int = Field(60, ge=1)
    tme_max_rpm: int = Field(20, ge=1)
    sandbox_url: str = "http://sandbox:8100"
    score_yellow: int = Field(30, ge=0, le=100)
    score_red: int = Field(60, ge=0, le=100)

    # --- служебные (не обязательны в .env)
    log_level: str = "INFO"
    db_echo: bool = False
    db_pool_size: int = 10
    outbox_batch_size: int = Field(50, ge=1)  # LIMIT 50 из 6.1
    outbox_max_attempts: int = Field(5, ge=1)  # «после 5 попыток — пропуск»
    outbox_poll_interval: float = Field(1.0, gt=0)
    # Подмножество модулей для автообнаружения (через запятую); пусто — все.
    kuzatuv_modules: str = ""
    # True — ошибка импорта api.py/handlers.py/seed.py модуля роняет запуск; False — лог ERROR и пропуск.
    kuzatuv_discovery_strict: bool = True
    cors_origins: str = "*"

    def warn_insecure_defaults(self) -> None:
        for name in ("api_token_inspector", "api_token_admin", "phone_hmac_secret"):
            if getattr(self, name).get_secret_value() in DEV_DEFAULT_SECRETS:
                log.warning("Переменная %s имеет значение по умолчанию из .env.example — смените её", name.upper())

    @property
    def enabled_modules(self) -> set[str] | None:
        names = {m.strip() for m in self.kuzatuv_modules.split(",") if m.strip()}
        return names or None


@lru_cache
def get_settings() -> Settings:
    return Settings()


def reset_settings_cache() -> None:
    """Сбросить кэш настроек (для тестов, после изменения env)."""
    get_settings.cache_clear()
