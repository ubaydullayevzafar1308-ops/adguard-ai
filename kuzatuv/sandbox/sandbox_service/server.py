"""HTTP API браузерной песочницы Kuzatuv (этап M8, раздел 7.5 ТЗ).

* ``GET /health`` — ``{"status": "ok", "browser": "ready", "landings": N}`` (503, если браузер не запустился);
* ``POST /render`` ``{"url": "...", "wait_seconds": 10, "idle_seconds": 10}`` (по умолчанию ждать ровно 10 с) →
  ``{final_url, html, screenshot_png_b64, redirect_chain, title, status, blocked, downloads_blocked, elapsed_ms}``;
  общий жёсткий таймаут — 30 с (``SANDBOX_HARD_TIMEOUT``), по истечении — 504;
* ``GET /landings`` и ``GET /landings/{host}/{path}`` — синтетические лендинги (для проверки ``curl`` внутри
  контейнера; браузер получает их через перехват запросов, без DNS).

Вызывается только из worker-pipeline (клиент — модуль graph, контракт в sandbox/README.md).
Запуск: ``python -m sandbox_service`` (или ``uvicorn --factory sandbox_service.server:create_app``).
"""

from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Response
from pydantic import BaseModel, Field

from .landings import LandingStore
from .policy import DEFAULT_LOCAL_ZONES, UrlError, validate_target_url
from .renderer import DEFAULT_IDLE_SECONDS, MAX_WAIT_SECONDS, PlaywrightRenderer, Renderer, RenderError

log = logging.getLogger("sandbox")

HARD_TIMEOUT_SECONDS = 30.0
DEFAULT_LANDINGS_DIR = Path(__file__).resolve().parents[1] / "landings"


class RenderIn(BaseModel):
    url: str = Field(..., max_length=2048, description="http(s) URL лендинга")
    wait_seconds: float = Field(MAX_WAIT_SECONDS, ge=0, le=MAX_WAIT_SECONDS, description="ждать до N секунд")
    idle_seconds: float = Field(
        DEFAULT_IDLE_SECONDS,
        ge=0,
        le=MAX_WAIT_SECONDS,
        description=(
            "по умолчанию 10 — ждать все wait_seconds (раздел 7.5: «ждать 10 с»); меньшее значение — досрочно "
            "закончить, если страница загружена и N секунд нет переходов главного фрейма"
        ),
    )


class BlockedRequest(BaseModel):
    url: str
    reason: str


class RenderOut(BaseModel):
    url: str
    final_url: str
    status: int | None
    title: str
    html: str
    html_truncated: bool
    screenshot_png_b64: str
    redirect_chain: list[str]
    blocked: list[BlockedRequest]
    downloads_blocked: list[str]
    elapsed_ms: int


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def create_app(
    renderer: Renderer | None = None,
    *,
    landings_dir: Path | None = None,
    hard_timeout: float | None = None,
    zones: tuple[str, ...] = DEFAULT_LOCAL_ZONES,
) -> FastAPI:
    store = LandingStore(Path(landings_dir or os.environ.get("SANDBOX_LANDINGS_DIR") or DEFAULT_LANDINGS_DIR))
    timeout = hard_timeout if hard_timeout is not None else _env_float("SANDBOX_HARD_TIMEOUT", HARD_TIMEOUT_SECONDS)
    timeout = min(timeout, HARD_TIMEOUT_SECONDS)
    if renderer is None:
        renderer = PlaywrightRenderer(
            store,
            zones=zones,
            block_trackers=_env_bool("SANDBOX_BLOCK_TRACKERS", True),
            allow_external=_env_bool("SANDBOX_ALLOW_EXTERNAL", True),
            max_concurrency=int(_env_float("SANDBOX_MAX_CONCURRENCY", 2)),
        )
    state: dict[str, str | None] = {"start_error": None}

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        try:
            await renderer.start()
        except Exception as exc:  # noqa: BLE001 — сервис остаётся живым, /health = 503
            state["start_error"] = str(exc).splitlines()[0][:300] if str(exc) else type(exc).__name__
            log.exception("Браузер не запустился")
        try:
            yield
        finally:
            await renderer.close()

    app = FastAPI(title="Kuzatuv sandbox", version="1.0", lifespan=lifespan)
    app.state.renderer = renderer
    app.state.landings = store
    app.state.hard_timeout = timeout

    @app.get("/health")
    async def health(response: Response) -> dict[str, object]:
        ok = bool(getattr(renderer, "ready", False))
        if not ok:
            response.status_code = 503
        return {
            "status": "ok" if ok else "degraded",
            "browser": "ready" if ok else "not_ready",
            "error": state["start_error"],
            "landings": len(store.hosts()),
            "hard_timeout_seconds": timeout,
        }

    @app.post("/render", response_model=RenderOut)
    async def render(body: RenderIn) -> RenderOut:
        try:
            url = validate_target_url(body.url, zones)
        except UrlError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        try:
            result = await asyncio.wait_for(
                renderer.render(url, wait_seconds=body.wait_seconds, idle_seconds=body.idle_seconds),
                timeout=timeout,
            )
        except TimeoutError as exc:
            raise HTTPException(status_code=504, detail=f"Превышен общий таймаут песочницы ({timeout:g} с)") from exc
        except RenderError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            log.exception("Ошибка рендера")
            raise HTTPException(status_code=500, detail="Внутренняя ошибка песочницы") from exc
        return RenderOut.model_validate(result.as_dict())

    @app.get("/landings")
    async def list_landings() -> dict[str, list[str]]:
        return {"hosts": store.hosts()}

    @app.get("/landings/{host}/{path:path}")
    async def get_landing(host: str, path: str = "") -> Response:
        resolved = store.resolve(host, "/" + path)
        if resolved is None:
            raise HTTPException(status_code=404, detail="Лендинг не найден")
        local = store.get(f"https://{host}/{path}")
        if local is None:
            raise HTTPException(status_code=404, detail="Лендинг не найден")
        return Response(content=local.body, media_type=local.content_type, headers={"Cache-Control": "no-store"})

    return app


def main() -> None:
    """``python -m sandbox_service``: логирование + uvicorn на 0.0.0.0:8100."""
    import uvicorn

    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s %(message)s"
    )
    uvicorn.run(
        create_app(),
        host=os.environ.get("SANDBOX_HOST", "0.0.0.0"),
        port=int(os.environ.get("SANDBOX_PORT", "8100")),
        log_level=os.environ.get("LOG_LEVEL", "info").lower(),
        access_log=False,
    )
