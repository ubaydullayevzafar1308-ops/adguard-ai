"""HTTP API песочницы без браузера: валидация, контракт ответа, жёсткий таймаут, ошибки, лендинги."""

from __future__ import annotations

import asyncio
import base64
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sandbox_service.renderer import RenderError, RenderResult
from sandbox_service.server import HARD_TIMEOUT_SECONDS, create_app

PNG_1PX = base64.b64encode(
    bytes.fromhex(
        "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
        "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082"
    )
).decode()


class FakeRenderer:
    def __init__(self, *, delay: float = 0.0, error: Exception | None = None, fail_start: bool = False) -> None:
        self.delay = delay
        self.error = error
        self.fail_start = fail_start
        self.ready = False
        self.calls: list[dict] = []
        self.closed = False

    async def start(self) -> None:
        if self.fail_start:
            raise RuntimeError("Executable doesn't exist")
        self.ready = True

    async def close(self) -> None:
        self.closed = True
        self.ready = False

    async def render(self, url: str, *, wait_seconds: float, idle_seconds: float) -> RenderResult:
        self.calls.append({"url": url, "wait_seconds": wait_seconds, "idle_seconds": idle_seconds})
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.error:
            raise self.error
        return RenderResult(
            url=url,
            final_url="https://fastprofit.example/start/",
            status=200,
            title="FastProfit — kafolatlangan daromad",
            html="<html><script>ym(97340218, 'init', {})</script></html>",
            html_truncated=False,
            screenshot_png_b64=PNG_1PX,
            redirect_chain=[url, "https://fastprofit.example/start/"],
            blocked=[{"url": "https://mc.yandex.ru/metrika/tag.js", "reason": "счётчик аналитики не загружается"}],
            downloads_blocked=[],
            elapsed_ms=1234,
        )


@pytest.fixture
def make_client(landings_dir: Path):
    clients: list[TestClient] = []

    def factory(renderer: FakeRenderer, **kw) -> TestClient:
        client = TestClient(create_app(renderer, landings_dir=landings_dir, **kw))
        client.__enter__()
        clients.append(client)
        return client

    yield factory
    for c in clients:
        c.__exit__(None, None, None)


def test_health_ready(make_client) -> None:
    r = make_client(FakeRenderer()).get("/health")
    assert r.status_code == 200
    data = r.json()
    assert data["status"] == "ok" and data["browser"] == "ready"
    assert data["landings"] >= 20
    assert data["hard_timeout_seconds"] == HARD_TIMEOUT_SECONDS == 30.0


def test_health_degraded_when_browser_fails(make_client) -> None:
    r = make_client(FakeRenderer(fail_start=True)).get("/health")
    assert r.status_code == 503
    assert r.json()["browser"] == "not_ready"
    assert "Executable" in r.json()["error"]


def test_lifespan_closes_renderer(landings_dir: Path) -> None:
    renderer = FakeRenderer()
    with TestClient(create_app(renderer, landings_dir=landings_dir)) as client:
        assert client.get("/health").status_code == 200
    assert renderer.closed


def test_render_contract(make_client) -> None:
    renderer = FakeRenderer()
    url = "https://go.fastprofit.example/?utm_source=syn_kripto_uz"
    r = make_client(renderer).post("/render", json={"url": url})
    assert r.status_code == 200, r.text
    data = r.json()
    for key in ("final_url", "html", "screenshot_png_b64", "redirect_chain", "title"):
        assert key in data
    assert data["final_url"] == "https://fastprofit.example/start/"
    assert data["redirect_chain"][0] == url
    assert base64.b64decode(data["screenshot_png_b64"]).startswith(b"\x89PNG")
    assert data["blocked"][0]["reason"]
    # по умолчанию: «открыть, ждать 10 с» (раздел 7.5) — без досрочного выхода
    assert renderer.calls == [{"url": url, "wait_seconds": 10.0, "idle_seconds": 10.0}]


def test_render_passes_wait_params(make_client) -> None:
    renderer = FakeRenderer()
    r = make_client(renderer).post(
        "/render", json={"url": "https://slimfit.example/", "wait_seconds": 10, "idle_seconds": 10}
    )
    assert r.status_code == 200
    assert renderer.calls[0]["wait_seconds"] == 10 and renderer.calls[0]["idle_seconds"] == 10


@pytest.mark.parametrize(
    "payload",
    [{"url": "https://a.example/", "wait_seconds": 11}, {"url": "https://a.example/", "wait_seconds": -1}, {}],
)
def test_render_rejects_bad_params(make_client, payload: dict) -> None:
    assert make_client(FakeRenderer()).post("/render", json=payload).status_code == 422


@pytest.mark.parametrize("url", ["file:///etc/passwd", "http://postgres:5432/", "javascript:alert(1)"])
def test_render_rejects_bad_url(make_client, url: str) -> None:
    renderer = FakeRenderer()
    r = make_client(renderer).post("/render", json={"url": url})
    assert r.status_code == 422
    assert isinstance(r.json()["detail"], str) and r.json()["detail"]
    assert renderer.calls == []


def test_hard_timeout(make_client) -> None:
    client = make_client(FakeRenderer(delay=5.0), hard_timeout=0.3)
    t0 = time.monotonic()
    r = client.post("/render", json={"url": "https://selftest.example/hang/"})
    elapsed = time.monotonic() - t0
    assert r.status_code == 504
    assert "таймаут" in r.json()["detail"]
    assert elapsed < 3


def test_hard_timeout_is_capped_at_30s(landings_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert create_app(FakeRenderer(), landings_dir=landings_dir, hard_timeout=120).state.hard_timeout == 30.0
    monkeypatch.setenv("SANDBOX_HARD_TIMEOUT", "999")
    assert create_app(FakeRenderer(), landings_dir=landings_dir).state.hard_timeout == 30.0
    monkeypatch.setenv("SANDBOX_HARD_TIMEOUT", "12")
    assert create_app(FakeRenderer(), landings_dir=landings_dir).state.hard_timeout == 12.0


def test_render_error_is_502(make_client) -> None:
    client = make_client(FakeRenderer(error=RenderError("Не удалось открыть страницу: net::ERR_NAME_NOT_RESOLVED")))
    r = client.post("/render", json={"url": "https://no-such-domain.org/"})
    assert r.status_code == 502
    assert "Не удалось открыть" in r.json()["detail"]


def test_unexpected_error_is_500(make_client) -> None:
    r = make_client(FakeRenderer(error=RuntimeError("boom"))).post("/render", json={"url": "https://x.example/"})
    assert r.status_code == 500
    assert r.json()["detail"] == "Внутренняя ошибка песочницы"


def test_landings_endpoints(make_client) -> None:
    client = make_client(FakeRenderer())
    hosts = client.get("/landings").json()["hosts"]
    assert "go.fastprofit.example" in hosts
    r = client.get("/landings/go.fastprofit.example/")
    assert r.status_code == 200
    assert "window.location.href" in r.text
    r2 = client.get("/landings/luckyspin-win.example/")
    assert "ym(96170431" in r2.text
    assert client.get("/landings/nope.example/").status_code == 404
    assert client.get("/landings/fastprofit.example/../../etc/passwd").status_code == 404
