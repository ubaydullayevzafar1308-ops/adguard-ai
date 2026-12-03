"""Сборка приложения: /health и /docs без токена, автообнаружение роутеров модулей, токен на всё остальное."""

from __future__ import annotations

import sys
import types

import httpx
import pytest
from fastapi import APIRouter

from kuzatuv.api.main import create_app, include_module_routers
from kuzatuv.core import modules


async def test_health_without_token(client: httpx.AsyncClient) -> None:
    r = await client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "db": "ok"}


async def test_docs_without_token(client: httpx.AsyncClient) -> None:
    assert (await client.get("/docs")).status_code == 200
    assert (await client.get("/openapi.json")).status_code == 200


def _fake_module(monkeypatch: pytest.MonkeyPatch, name: str, **parts: types.ModuleType) -> None:
    """Зарегистрировать в sys.modules фейковый пакет kuzatuv.<name> с частями (api, handlers, seed)."""
    pkg = types.ModuleType(f"kuzatuv.{name}")
    pkg.__path__ = []  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, f"kuzatuv.{name}", pkg)
    for part, mod in parts.items():
        monkeypatch.setitem(sys.modules, f"kuzatuv.{name}.{part}", mod)
    original = modules.module_names
    monkeypatch.setattr(modules, "module_names", lambda: [*original(), name])


async def test_module_router_requests(monkeypatch: pytest.MonkeyPatch, sessionmaker, inspector_headers) -> None:
    router = APIRouter()

    @router.get("/v1/fake")
    async def fake() -> dict[str, bool]:
        return {"ok": True}

    api_mod = types.ModuleType("kuzatuv.fakemod.api")
    api_mod.router = router  # type: ignore[attr-defined]
    _fake_module(monkeypatch, "fakemod", api=api_mod)
    app = create_app(strict=True)
    assert "fakemod" in app.state.modules
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        assert (await c.get("/v1/fake")).status_code == 401
        r = await c.get("/v1/fake", headers=inspector_headers)
        assert r.status_code == 200 and r.json() == {"ok": True}


def test_broken_module_strict_and_lenient(monkeypatch: pytest.MonkeyPatch) -> None:
    api_mod = types.ModuleType("kuzatuv.brokenmod.api")  # нет router
    _fake_module(monkeypatch, "brokenmod", api=api_mod)
    from fastapi import FastAPI

    with pytest.raises(TypeError):
        include_module_routers(FastAPI(), strict=True)
    assert "brokenmod" not in include_module_routers(FastAPI(), strict=False)


def test_missing_parts_are_skipped() -> None:
    # модули без api.py/handlers.py — норма
    found = modules.discover("definitely_missing_part", strict=True)
    assert found == []


def test_module_order(monkeypatch: pytest.MonkeyPatch) -> None:
    from kuzatuv.core.config import get_settings

    names = modules.module_names()
    assert "core" not in names and "api" not in names and "workers" not in names
    known = [m for m in modules.MODULE_ORDER if m in names]
    assert names[: len(known)] == known
    monkeypatch.setenv("KUZATUV_MODULES", "nonexistent")
    get_settings.cache_clear()
    try:
        assert modules.module_names() == []
    finally:
        monkeypatch.delenv("KUZATUV_MODULES")
        get_settings.cache_clear()
