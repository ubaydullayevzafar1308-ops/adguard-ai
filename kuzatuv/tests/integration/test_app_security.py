"""Раздел 10 ТЗ: все эндпоинты, кроме /health и /docs, требуют токен (проверка по всем найденным роутам)."""

from __future__ import annotations

import re

import httpx
import pytest
from fastapi.routing import APIRoute

from kuzatuv.api.main import PUBLIC_PATHS, create_app

pytestmark = pytest.mark.integration


def _concrete(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "1", path)


async def test_auth_all_routes_require_token(sessionmaker, blob_store) -> None:
    app = create_app(strict=True)  # интеграция: ошибка импорта любого модуля — падение
    routes = [r for r in app.routes if isinstance(r, APIRoute) and r.path not in PUBLIC_PATHS]
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        for route in routes:
            for method in sorted(route.methods - {"HEAD", "OPTIONS"}):
                r = await client.request(method, _concrete(route.path))
                assert r.status_code == 401, f"{method} {route.path} доступен без токена ({r.status_code})"
                r = await client.request(method, _concrete(route.path), headers={"Authorization": "Bearer nope"})
                assert r.status_code == 401, f"{method} {route.path} принимает неверный токен"


async def test_public_endpoints(sessionmaker, blob_store) -> None:
    app = create_app(strict=True)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        assert (await client.get("/health")).status_code == 200
        assert (await client.get("/docs")).status_code == 200
