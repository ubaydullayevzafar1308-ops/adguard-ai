"""docker-compose.yml: всё из core/config.py и .env.example настраивается через .env (5-20)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from kuzatuv.core.config import Settings

yaml = pytest.importorskip("yaml")

ROOT = Path(__file__).resolve().parents[2]
APP_SERVICES = ("migrate", "api", "worker-collector", "worker-pipeline")
COMPOSE_ONLY = {"POSTGRES_HOST_PORT", "API_HOST_PORT", "WITH_ML"}
# читает inference напрямую из окружения (не config.py); в контейнер приходят через env_file .env
INFERENCE_ONLY = {
    "KUZATUV_OCR_BACKEND",
    "XATTOT_MODEL_DIR",
    "KUZATUV_PADDLE_LANG",
    "KUZATUV_CLIP_CACHE_DIR",
    "KUZATUV_OCR_THREADS",
}
# читают модули напрямую из окружения (не config.py); в контейнер приходят через env_file .env
MODULE_ONLY = {
    "CLASSIFICATOR_RESCORE_ON_PUBLISH",
    "CLASSIFICATOR_RESCORE_LIMIT",
    "KUZATUV_GRAPH_OCR",
    "KUZATUV_GRAPH_LINK_RECHECK_HOURS",
    "KUZATUV_GRAPH_SEEDS",
    "KUZATUV_REQUEST_TEMPLATES",
    "KUZATUV_KNOWLEDGE_SEEDS",
    "OLX_POLL_MINUTES",
}
# сборка образа (ARG Dockerfile) и стандартные переменные библиотек (задаёт Dockerfile/окружение), не настройки Kuzatuv
BUILD_ONLY = {"XATTOT_MODEL_URL", "XATTOT_MODEL_SHA256", "HF_HUB_OFFLINE", "OMP_NUM_THREADS"}
ENV_RE = re.compile(
    r"""(?:environ(?:\.get)?\(|environ\[|getenv\(|_env_int\()\s*["']([A-Z][A-Z0-9_]+)["']"""
    r"""|^[A-Z][A-Z0-9_]*_ENV\s*=\s*["']([A-Z][A-Z0-9_]+)["']""",
    re.MULTILINE,
)


def _compose() -> dict:
    return yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))


def _env_example_vars() -> set[str]:
    names = set()
    for line in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines():
        m = re.match(r"^#?\s*([A-Z][A-Z0-9_]*)=", line.strip())
        if m:
            names.add(m.group(1))
    return names


@pytest.mark.parametrize("service", APP_SERVICES)
def test_app_services_read_dotenv(service: str) -> None:
    svc = _compose()["services"][service]
    env_files = svc.get("env_file")
    assert env_files, f"{service}: нет env_file — значения из .env не попадут в контейнер"
    entries = [e if isinstance(e, dict) else {"path": e} for e in env_files]
    assert any(e["path"] == ".env" and e.get("required") is False for e in entries), entries


@pytest.mark.parametrize("service", APP_SERVICES)
def test_every_setting_is_passed_to_app_services(service: str) -> None:
    environment = _compose()["services"][service]["environment"]
    settings_vars = {name.upper() for name in Settings.model_fields}
    missing = settings_vars - set(environment)
    # каждая переменная config.py явно перечислена (обязательные — со значением по умолчанию,
    # необязательные — сквозняком из shell); значения из .env дополнительно приходят через env_file
    assert not missing, f"{service}: не передаются в контейнер {sorted(missing)}"


def test_env_example_covers_settings() -> None:
    documented = _env_example_vars()
    settings_vars = {name.upper() for name in Settings.model_fields}
    assert settings_vars <= documented, sorted(settings_vars - documented)
    extra = documented - settings_vars
    allowed = COMPOSE_ONLY | INFERENCE_ONLY | MODULE_ONLY
    assert extra <= allowed, sorted(extra - allowed)


def test_env_example_covers_inference_env_vars() -> None:
    """Каждая переменная ``KUZATUV_*``, которую inference читает из окружения, описана в .env.example."""
    pattern = re.compile(r"""(?:environ(?:\.get)?\(|environ\[|getenv\(|_env_int\()\s*["'](KUZATUV_[A-Z0-9_]+)["']""")
    used: set[str] = set()
    for path in (ROOT / "kuzatuv" / "inference").rglob("*.py"):
        used |= set(pattern.findall(path.read_text(encoding="utf-8")))
    assert "KUZATUV_OCR_THREADS" in used, "регулярное выражение больше не находит переменные inference"
    assert used <= _env_example_vars(), sorted(used - _env_example_vars())
    assert used <= INFERENCE_ONLY, sorted(used - INFERENCE_ONLY)


def test_env_example_covers_module_env_vars() -> None:
    """Каждая переменная, которую модули читают из окружения мимо config.py, описана в .env.example."""
    settings_vars = {name.upper() for name in Settings.model_fields}
    used: set[str] = set()
    for path in (ROOT / "kuzatuv").rglob("*.py"):
        for direct, constant in ENV_RE.findall(path.read_text(encoding="utf-8")):
            used.add(direct or constant)
    assert {"CLASSIFICATOR_RESCORE_ON_PUBLISH", "KUZATUV_GRAPH_OCR"} <= used, "регулярное выражение устарело"
    undocumented = used - settings_vars - _env_example_vars() - BUILD_ONLY
    assert not undocumented, f".env.example не описывает {sorted(undocumented)}"
    assert MODULE_ONLY <= used, sorted(MODULE_ONLY - used)
