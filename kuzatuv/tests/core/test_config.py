"""Настройки из env (раздел 5 ТЗ)."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from kuzatuv.core.config import Settings

ROOT = Path(__file__).resolve().parents[2]


def test_env_example_matches_tz_section_5() -> None:
    text = (ROOT / ".env.example").read_text(encoding="utf-8")
    lines = [ln for ln in text.splitlines() if ln.strip() and not ln.startswith("#")]
    keys = [ln.split("=", 1)[0] for ln in lines]
    assert keys == [
        "DATABASE_URL",
        "BLOB_DIR",
        "API_TOKEN_INSPECTOR",
        "API_TOKEN_ADMIN",
        "PHONE_HMAC_SECRET",
        "POLL_HOT_MINUTES",
        "POLL_COLD_MINUTES",
        "TME_MAX_RPM",
        "SANDBOX_URL",
        "SCORE_YELLOW",
        "SCORE_RED",
    ]
    # каждая переменная .env.example — поле настроек
    fields = {name.upper() for name in Settings.model_fields}
    assert set(keys) <= fields
    # и наоборот: каждое поле настроек описано в .env.example (необязательные — комментарием)
    documented = {ln.lstrip("# ").split("=", 1)[0] for ln in text.splitlines() if "=" in ln}
    assert fields <= documented, fields - documented


def test_settings_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SCORE_RED", "70")
    monkeypatch.setenv("TME_MAX_RPM", "5")
    monkeypatch.setenv("KUZATUV_MODULES", "collector, graph")
    settings = Settings(_env_file=None)
    assert settings.score_red == 70 and settings.tme_max_rpm == 5
    assert settings.enabled_modules == {"collector", "graph"}
    # секреты не попадают в repr
    assert "test-admin-token" not in repr(settings)


def test_insecure_defaults_warning(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    monkeypatch.setenv("API_TOKEN_ADMIN", "change-me-admin")
    with caplog.at_level(logging.WARNING, logger="kuzatuv.core.config"):
        Settings(_env_file=None).warn_insecure_defaults()
    assert any("API_TOKEN_ADMIN" in r.getMessage() for r in caplog.records)


def test_gitignore_has_env() -> None:
    assert ".env" in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
