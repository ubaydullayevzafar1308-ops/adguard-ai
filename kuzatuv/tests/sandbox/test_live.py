"""Песочница с настоящим Chromium (маркер integration).

Нужен запущенный образ песочницы: ``KUZATUV_SANDBOX_LIVE_URL=http://127.0.0.1:18100`` (см. sandbox/README.md).
Без переменной тесты пропускаются (в общем прогоне нет сети и браузера).
"""

from __future__ import annotations

import base64
import io
import os
import time

import httpx
import pytest

pytestmark = pytest.mark.integration

LIVE_URL = os.environ.get("KUZATUV_SANDBOX_LIVE_URL")


@pytest.fixture(scope="module")
def live() -> httpx.Client:
    if not LIVE_URL:
        pytest.skip("KUZATUV_SANDBOX_LIVE_URL не задан — нет запущенной песочницы")
    client = httpx.Client(base_url=LIVE_URL, timeout=40)
    try:
        r = client.get("/health")
    except httpx.HTTPError as exc:
        pytest.skip(f"песочница недоступна: {exc}")
    assert r.status_code == 200, r.text
    assert r.json()["browser"] == "ready"
    yield client
    client.close()


def _png_size(b64: str) -> tuple[int, int]:
    from PIL import Image

    data = base64.b64decode(b64)
    assert data.startswith(b"\x89PNG")
    return Image.open(io.BytesIO(data)).size


def test_js_redirect_landing(live: httpx.Client) -> None:
    url = "https://go.fastprofit.example/?utm_source=syn_kripto_uz&aff=syn101"
    r = live.post("/render", json={"url": url})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["final_url"] == "https://fastprofit.example/start/"
    assert data["redirect_chain"][0] == url
    assert data["redirect_chain"][-1] == "https://fastprofit.example/start/"
    assert "ym(97340218" in data["html"] and "fbq('init', '1100000000000002')" in data["html"]
    assert data["title"] == "FastProfit — kafolatlangan daromad"
    assert _png_size(data["screenshot_png_b64"]) == (1280, 800)
    assert any("mc.yandex.ru" in b["url"] for b in data["blocked"])
    # умолчание (раздел 7.5): «открыть, ждать 10 с» — ровно 10 с ожидания, плюс скриншот/HTML
    assert 9_900 <= data["elapsed_ms"] < 13_000


def test_explicit_short_idle_returns_early(live: httpx.Client) -> None:
    """Досрочный выход — только если клиент явно передал idle_seconds < wait_seconds."""
    url = "https://go.fastprofit.example/?utm_source=syn_kripto_uz&aff=syn101"
    r = live.post("/render", json={"url": url, "idle_seconds": 3})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["final_url"] == "https://fastprofit.example/start/"
    assert data["elapsed_ms"] < 9_000


def test_meta_refresh_to_brand(live: httpx.Client) -> None:
    r = live.post("/render", json={"url": "https://adhub.example/go/slimfit/"})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["final_url"] == "https://slimfit.example/"
    assert data["redirect_chain"] == ["https://adhub.example/go/slimfit/", "https://slimfit.example/"]
    assert "G-SYNBRD0001" in data["html"]


def test_mirror_landing_trackers(live: httpx.Client) -> None:
    data = live.post("/render", json={"url": "https://luckyspin-win.example/?ref=syn_kino_tv"}).json()
    assert data["final_url"].startswith("https://luckyspin-win.example/")
    assert "ym(96170431" in data["html"]


def test_forms_not_submitted(live: httpx.Client) -> None:
    data = live.post("/render", json={"url": "https://selftest.example/autosubmit/"}).json()
    assert data["final_url"] == "https://selftest.example/autosubmit/"
    assert "FORM SUBMITTED" not in data["html"]
    assert "blocked:3" in data["html"]  # submit(), requestSubmit(), click по кнопке — все погашены
    assert any(b["url"].endswith("/collect") and "POST" in b["reason"] for b in data["blocked"])


def test_downloads_blocked(live: httpx.Client) -> None:
    data = live.post("/render", json={"url": "https://selftest.example/download/"}).json()
    assert data["downloads_blocked"] == ["https://selftest.example/download/file.pdf"]
    direct = live.post("/render", json={"url": "https://fastprofit.example/files/shartnoma.pdf"})
    assert direct.status_code == 200, direct.text
    assert direct.json()["downloads_blocked"] == ["https://fastprofit.example/files/shartnoma.pdf"]


def test_popup_and_dialog_closed(live: httpx.Client) -> None:
    r = live.post("/render", json={"url": "https://selftest.example/popup/"})
    assert r.status_code == 200, r.text
    assert r.json()["final_url"] == "https://selftest.example/popup/"


def test_invalid_and_internal_urls(live: httpx.Client) -> None:
    assert live.post("/render", json={"url": "file:///etc/passwd"}).status_code == 422
    assert live.post("/render", json={"url": "http://postgres:5432/"}).status_code == 422
    r = live.post("/render", json={"url": "https://missing.example/"})
    assert r.status_code == 200 and r.json()["status"] == 404


def test_hanging_page_hits_hard_timeout(live: httpx.Client) -> None:
    t0 = time.monotonic()
    r = live.post("/render", json={"url": "https://selftest.example/hang/"})
    elapsed = time.monotonic() - t0
    assert r.status_code == 504, r.text
    assert "таймаут" in r.json()["detail"]
    assert elapsed <= 32
    # после зависшей страницы песочница продолжает работать
    assert live.get("/health").json()["browser"] == "ready"
    assert live.post("/render", json={"url": "https://slimfit.example/"}).status_code == 200


def test_landings_static(live: httpx.Client) -> None:
    hosts = live.get("/landings").json()["hosts"]
    assert "go.fastprofit.example" in hosts and "selftest.example" in hosts
    page = live.get("/landings/go.fastprofit.example/").text
    assert "window.location.href" in page
