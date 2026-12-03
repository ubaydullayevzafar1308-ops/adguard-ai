"""Сборка FastAPI-приложения: /health и /docs без токена, роутеры модулей — автообнаружением и с токеном.

Модулю достаточно положить ``kuzatuv/<module>/api.py`` с ``router = APIRouter(...)`` — трогать этот файл не нужно.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

import kuzatuv
from kuzatuv.core.config import get_settings
from kuzatuv.core.db import dispose_engine, get_sessionmaker, ping
from kuzatuv.core.logging import setup_logging
from kuzatuv.core.modules import discover
from kuzatuv.core.security import require_auth

log = logging.getLogger(__name__)

#: Пути, доступные без токена (раздел 10 ТЗ). /openapi.json нужен самой странице /docs.
PUBLIC_PATHS = frozenset({"/health", "/docs", "/docs/oauth2-redirect", "/openapi.json"})
FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    setup_logging()  # маскирование телефонов/токенов, в т.ч. в логах uvicorn (раздел 10)
    get_settings().warn_insecure_defaults()
    yield
    await dispose_engine()


def include_module_routers(app: FastAPI, *, strict: bool | None = None) -> list[str]:
    """Подключить ``router`` из каждого ``kuzatuv/<module>/api.py``; все его пути требуют токен."""
    included: list[str] = []
    for found in discover("api", strict=strict):
        router = getattr(found.part, "router", None)
        if not isinstance(router, APIRouter):
            msg = f"kuzatuv.{found.module}.api не содержит router: APIRouter"
            if strict if strict is not None else get_settings().kuzatuv_discovery_strict:
                raise TypeError(msg)
            log.error(msg)
            continue
        app.include_router(router, dependencies=[Depends(require_auth)])
        included.append(found.module)
    return included


def create_app(*, strict: bool | None = None) -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="Mentalista API",
        description=(
            "MVP поиска недобросовестной рекламы в публичных Telegram-каналах. "
            "Все эндпоинты, кроме /health и /docs, требуют заголовок `Authorization: Bearer <токен>`. "
            "Решение о нарушении всегда принимает человек (роль inspector)."
        ),
        version=kuzatuv.__version__,
        docs_url="/docs",
        redoc_url=None,
        lifespan=lifespan,
    )
    origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
    if origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            allow_methods=["*"],
            allow_headers=["Authorization", "Content-Type"],
            # имя файла выгрузок (evidence.zip, blocklist) читается фронтом из Content-Disposition
            expose_headers=["Content-Disposition"],
        )

    @app.get("/health", tags=["служебное"], summary="Проверка живости (без токена)")
    async def health() -> JSONResponse:
        db_ok = True
        try:
            async with get_sessionmaker()() as session:
                await ping(session)
        except Exception:
            log.exception("Health: база данных недоступна")
            db_ok = False
        body = {"status": "ok" if db_ok else "degraded", "db": "ok" if db_ok else "недоступна"}
        return JSONResponse(body, status_code=200 if db_ok else 503)

    app.state.modules = include_module_routers(app, strict=strict)

    # Статический фронтенд (HTML без данных; данные — только через API с токеном).
    if (FRONTEND_DIR / "index.html").exists():
        app.mount("/ui", StaticFiles(directory=FRONTEND_DIR, html=True), name="ui")
    return app


app = create_app()
