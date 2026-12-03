"""Разрешение ссылок: httpx с follow_redirects (таймаут 10 с), песочница для пустых/JS-лендингов, SSRF."""

from __future__ import annotations

import base64
import inspect

import httpx
import pytest
import respx

from kuzatuv.graph import resolver

SANDBOX = "http://sandbox.test:8100"
PAGE = "<html><body><h1>Brand</h1><p>" + "Matn " * 30 + "</p><script>ym(12345678, 'init', {})</script></body></html>"


@respx.mock
async def test_redirect_chain_301_302_200() -> None:
    respx.get("https://a.example/start").mock(
        return_value=httpx.Response(301, headers={"Location": "https://b.example/next"})
    )
    respx.get("https://b.example/next").mock(
        return_value=httpx.Response(302, headers={"Location": "https://brand.example/landing"})
    )
    respx.get("https://brand.example/landing").mock(
        return_value=httpx.Response(200, text=PAGE, headers={"content-type": "text/html"})
    )
    sandbox = respx.post(f"{SANDBOX}/render")
    res = await resolver.resolve_url("https://a.example/start")
    assert res.via == "httpx"
    assert res.redirect_chain == [
        "https://a.example/start",
        "https://b.example/next",
        "https://brand.example/landing",
    ]
    assert res.final_url == "https://brand.example/landing"
    assert res.final_domain == "brand.example"
    assert res.trackers == {"brand.example": ["metrika:12345678"]}
    assert res.http_status == 200 and res.responded
    assert not sandbox.called  # нормальный лендинг — песочница не нужна


def test_timeout_is_10_seconds_and_follow_redirects() -> None:
    assert resolver.RESOLVE_TIMEOUT_SECONDS == 10.0
    src = inspect.getsource(resolver.fetch_with_httpx)
    assert "follow_redirects=True" in src
    assert "httpx.Timeout(RESOLVE_TIMEOUT_SECONDS)" in src


@respx.mock
async def test_timeout_falls_back_to_sandbox_error_recorded() -> None:
    respx.get("https://slow.example/").mock(side_effect=httpx.ReadTimeout("timed out"))
    respx.post(f"{SANDBOX}/render").mock(return_value=httpx.Response(504, json={"detail": "Превышен таймаут"}))
    res = await resolver.resolve_url("https://slow.example/")
    assert res.via == "error"
    assert "ReadTimeout" in (res.error or "") and "504" in (res.error or "")


def _sandbox_ok(final_url: str, html: str, chain: list[str]) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "url": chain[0],
            "final_url": final_url,
            "status": 200,
            "html": html,
            "screenshot_png_b64": base64.b64encode(b"\x89PNG fake").decode(),
            "redirect_chain": chain,
        },
    )


@pytest.mark.parametrize(
    "html",
    [
        '<html><script>setTimeout(function(){window.location.href = "https://brand.example/";}, 300)</script></html>',
        '<html><script>location.replace("https://brand.example/")</script>' + "x" * 300 + "</html>",
        '<html><head><meta http-equiv="refresh" content="1; url=https://brand.example/"></head>'
        "<body>" + "Matn " * 30 + "</body></html>",
        "",  # пустой лендинг
        "<html><body><div id=app></div><script src=app.js></script></body></html>",  # нет видимого текста
    ],
)
@respx.mock
async def test_js_redirect_or_empty_landing_goes_to_sandbox(html: str) -> None:
    respx.get("https://go.example/").mock(
        return_value=httpx.Response(200, text=html, headers={"content-type": "text/html"})
    )
    sandbox = respx.post(f"{SANDBOX}/render").mock(
        return_value=_sandbox_ok(
            "https://brand.example/",
            "<html><script>fbq('init', '1100000000000009')</script></html>",
            ["https://go.example/", "https://brand.example/"],
        )
    )
    res = await resolver.resolve_url("https://go.example/")
    assert sandbox.called
    body = sandbox.calls.last.request.content
    assert b'"url":"https://go.example/"' in body.replace(b" ", b"")
    assert b'"wait_seconds":10' in body.replace(b" ", b"")
    assert res.via == "sandbox"
    assert res.final_url == "https://brand.example/"
    assert res.redirect_chain == ["https://go.example/", "https://brand.example/"]
    assert res.trackers["brand.example"] == ["fb:1100000000000009"]
    assert res.screenshot_png == b"\x89PNG fake"


@respx.mock
async def test_dns_failure_goes_to_sandbox() -> None:
    respx.get("https://go.fastprofit.example/?aff=1").mock(side_effect=httpx.ConnectError("Name or service not known"))
    respx.post(f"{SANDBOX}/render").mock(
        return_value=_sandbox_ok(
            "https://fastprofit.example/start/",
            '<html>ym(97340218, "init")</html>',
            ["https://go.fastprofit.example/?aff=1", "https://fastprofit.example/start/"],
        )
    )
    res = await resolver.resolve_url("https://go.fastprofit.example/?aff=1")
    assert res.via == "sandbox"
    assert res.final_domain == "fastprofit.example"
    assert res.trackers == {"fastprofit.example": ["metrika:97340218"]}


def test_js_redirect_detector() -> None:
    assert resolver.has_js_redirect('window.location.href = "x"')
    assert resolver.has_js_redirect("document.location='x'")
    assert resolver.has_js_redirect("location.assign('x')")
    assert resolver.has_js_redirect('<META HTTP-EQUIV="Refresh" content="0;url=x">')
    assert not resolver.has_js_redirect("if (location.href == 'x') {}")
    assert not resolver.needs_sandbox(PAGE)


# --------------------------------------------------------------------------- SSRF (10-20)


@pytest.mark.parametrize(
    "url",
    [
        "http://postgres:5432/",
        "http://127.0.0.1/",
        "http://localhost:8000/",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.5/",
        "http://192.168.1.1/",
        "http://[::1]/",
        "http://sandbox:8100/render",
        "http://api.internal/",
        "file:///etc/passwd",
        "ftp://example.com/",
        "http://user:pass@example.com/",
        "http://example.com:5432/",
    ],
)
@respx.mock
async def test_ssrf_internal_addresses_refused(url: str) -> None:
    route = respx.route()  # любой запрос — ошибка теста
    res = await resolver.resolve_url(url)
    assert res.via == "skipped"
    assert res.error
    assert not route.called


@respx.mock
async def test_ssrf_redirect_to_internal_refused() -> None:
    respx.get("https://evil.example/").mock(
        return_value=httpx.Response(302, headers={"Location": "http://127.0.0.1:8000/v1/cases"})
    )
    internal = respx.get("http://127.0.0.1:8000/v1/cases")
    sandbox = respx.post(f"{SANDBOX}/render")
    res = await resolver.resolve_url("https://evil.example/")
    assert res.via == "skipped"
    assert not internal.called and not sandbox.called


async def test_ssrf_dns_to_private(monkeypatch: pytest.MonkeyPatch) -> None:
    async def private(host: str) -> bool:
        return host == "rebind.example"

    monkeypatch.setattr(resolver, "resolves_to_private", private)
    with respx.mock:
        route = respx.route()
        res = await resolver.resolve_url("https://rebind.example/")
    assert res.via == "skipped" and not route.called


@respx.mock
async def test_sandbox_final_url_internal_refused() -> None:
    respx.get("https://go.example/").mock(side_effect=httpx.ConnectError("dns"))
    respx.post(f"{SANDBOX}/render").mock(return_value=_sandbox_ok("http://10.1.2.3/", "", ["https://go.example/"]))
    res = await resolver.resolve_url("https://go.example/")
    assert res.via != "sandbox"


@respx.mock
async def test_phone_in_url_masked() -> None:
    respx.get(url__regex=r"https://shop\.example/.*").mock(
        return_value=httpx.Response(200, text=PAGE, headers={"content-type": "text/html"})
    )
    res = await resolver.resolve_url("https://shop.example/call?tel=+998901234567")
    assert "998901234567" not in " ".join(res.redirect_chain + [res.url, res.final_url or ""])
