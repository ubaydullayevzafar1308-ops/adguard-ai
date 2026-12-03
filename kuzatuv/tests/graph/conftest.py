"""Фикстуры тестов graph.

* OCR в тестах выключен (тяжёлая модель): ``service._ocr_text`` → "" (тест OCR подменяет сам).
* Проверка DNS в SSRF-защите не ходит в сеть (``resolver.resolves_to_private`` → False).
* ``synthetic_web`` — эмуляция сайтов синтетики без сети (respx): httpx получает статические лендинги
  ``sandbox/landings/<домен>/…``, а ``POST {SANDBOX_URL}/render`` отвечает как песочница (sandbox/README.md):
  проходит JS-редиректы/meta refresh по ``manifest.landings``, возвращает HTML, цепочку и PNG-скриншот.
* ``graph_registry`` — реестр обработчиков graph + collector (без соседей, которых ещё нет).
"""

from __future__ import annotations

import base64
import importlib.util
import json
import sys
import zlib
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any
from urllib.parse import urlsplit

import httpx
import pytest
import respx

ROOT = Path(__file__).resolve().parents[2]
SYNTHETIC_OUT = ROOT / "data" / "synthetic" / "out"
LANDINGS = ROOT / "sandbox" / "landings"
GENERATOR = ROOT / "data" / "synthetic" / "make_synthetic.py"
SANDBOX_URL = "http://sandbox.test:8100"


@pytest.fixture(autouse=True)
def _no_ocr_no_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    from kuzatuv.graph import resolver, service

    async def no_ocr(media: Any) -> str:
        return ""

    async def not_private(host: str) -> bool:
        return False

    monkeypatch.setattr(service, "_ocr_text", no_ocr)
    monkeypatch.setattr(resolver, "resolves_to_private", not_private)


@pytest.fixture(scope="session")
def manifest() -> dict[str, Any]:
    return json.loads((SYNTHETIC_OUT / "manifest.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="session")
def synth() -> ModuleType:
    name = "kuzatuv_make_synthetic_graph_tests"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, GENERATOR)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def png_bytes(seed: str) -> bytes:
    """Маленький валидный PNG (1×1), разный для разных seed."""
    color = zlib.crc32(seed.encode()) & 0xFFFFFF
    raw = b"\x00" + color.to_bytes(3, "big")

    def chunk(tag: bytes, data: bytes) -> bytes:
        return len(data).to_bytes(4, "big") + tag + data + (zlib.crc32(tag + data) & 0xFFFFFFFF).to_bytes(4, "big")

    ihdr = (1).to_bytes(4, "big") + (1).to_bytes(4, "big") + bytes([8, 2, 0, 0, 0])
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


class SyntheticWeb:
    """Сайты синтетики: httpx-лендинги и эмулятор песочницы."""

    def __init__(self, manifest: dict[str, Any], *, dns: bool) -> None:
        self.dns = dns
        self.landings = {self._key(lp["url"]): lp for lp in manifest["landings"]}
        self.sandbox_calls: list[str] = []
        self.http_calls: list[str] = []

    @staticmethod
    def _key(url: str) -> str:
        parts = urlsplit(url)
        path = parts.path or "/"
        if not path.endswith("/"):
            path += "/"
        return f"{parts.hostname}{path}"

    def landing(self, url: str) -> dict[str, Any] | None:
        return self.landings.get(self._key(url))

    def html(self, url: str) -> str | None:
        lp = self.landing(url)
        if lp is None:
            return None
        return (LANDINGS / lp["file"]).read_text(encoding="utf-8")

    def http_get(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        self.http_calls.append(url)
        if not self.dns:
            raise httpx.ConnectError("[Errno 8] nodename nor servname provided, or not known", request=request)
        body = self.html(url)
        if body is None:
            return httpx.Response(404, text="Not found", headers={"content-type": "text/html"})
        return httpx.Response(200, text=body, headers={"content-type": "text/html; charset=utf-8"})

    def render(self, request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        url = payload["url"]
        self.sandbox_calls.append(url)
        chain = [url]
        current = url
        for _ in range(5):
            lp = self.landing(current)
            if lp is None:
                return httpx.Response(502, json={"detail": "Страницу не удалось открыть"})
            nxt = lp.get("js_redirect_to") or lp.get("meta_refresh_to")
            if not nxt:
                break
            current = nxt
            chain.append(current)
        html = self.html(current) or ""
        return httpx.Response(
            200,
            json={
                "url": url,
                "final_url": current,
                "status": 200,
                "title": "",
                "html": html,
                "html_truncated": False,
                "screenshot_png_b64": base64.b64encode(png_bytes(current)).decode(),
                "redirect_chain": chain,
                "blocked": [],
                "downloads_blocked": [],
                "elapsed_ms": 10,
            },
        )


@pytest.fixture
def synthetic_web(manifest: dict[str, Any]) -> Iterator[SyntheticWeb]:
    """Сайты синтетики «с DNS»: httpx получает лендинги, JS-редирект/meta refresh → песочница."""
    web = SyntheticWeb(manifest, dns=True)
    with respx.mock(assert_all_called=False) as router:
        router.post(f"{SANDBOX_URL}/render").mock(side_effect=web.render)
        router.get(url__regex=r"^https?://[^/]+\.example(/.*)?$").mock(side_effect=web.http_get)
        yield web


@pytest.fixture
def synthetic_web_no_dns(manifest: dict[str, Any]) -> Iterator[SyntheticWeb]:
    """Как в worker-pipeline: зона ``.example`` не резолвится → всё через песочницу."""
    web = SyntheticWeb(manifest, dns=False)
    with respx.mock(assert_all_called=False) as router:
        router.post(f"{SANDBOX_URL}/render").mock(side_effect=web.render)
        router.get(url__regex=r"^https?://[^/]+\.example(/.*)?$").mock(side_effect=web.http_get)
        yield web


@pytest.fixture
def graph_registry():  # type: ignore[no-untyped-def]
    from kuzatuv.collector import handlers as collector_handlers
    from kuzatuv.core.events import HandlerRegistry
    from kuzatuv.graph import handlers

    registry = HandlerRegistry()
    handlers.register(registry)
    collector_handlers.register(registry)
    return registry
