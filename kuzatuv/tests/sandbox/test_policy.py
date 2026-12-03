"""Политика песочницы: допустимые URL и решения по запросам страницы (без браузера)."""

from __future__ import annotations

import pytest
from sandbox_service.policy import Action, UrlError, decide, is_internal_host, validate_target_url


@pytest.mark.parametrize(
    "url",
    [
        "https://go.fastprofit.example/?utm_source=syn",
        "http://luckyspin-win.example/",
        "https://example.org/path?q=1",
        "  https://slimfit.example/  ",
    ],
)
def test_valid_urls(url: str) -> None:
    assert validate_target_url(url) == url.strip()


@pytest.mark.parametrize(
    ("url", "fragment"),
    [
        ("", "Пустой"),
        ("ftp://files.example/x", "только http"),
        ("file:///etc/passwd", "только http"),
        ("javascript:alert(1)", "только http"),
        ("data:text/html,<h1>x</h1>", "только http"),
        ("https://", "нет хоста"),
        ("https://user:pass@site.example.org/", "логином"),
        ("http://localhost:8000/health", "Внутренние"),
        ("http://127.0.0.1/", "Внутренние"),
        ("http://10.1.2.3/", "Внутренние"),
        ("http://192.168.0.10/", "Внутренние"),
        ("http://169.254.169.254/latest/meta-data", "Внутренние"),
        ("http://[::1]/", "Внутренние"),
        ("http://postgres:5432/", "Внутренние"),
        ("http://worker-pipeline/", "Внутренние"),
        ("https://a.example/" + "x" * 2100, "длиннее"),
    ],
)
def test_invalid_urls(url: str, fragment: str) -> None:
    with pytest.raises(UrlError) as exc:
        validate_target_url(url)
    assert fragment in str(exc.value)


def test_internal_host_detection() -> None:
    assert is_internal_host("postgres")
    assert is_internal_host("api.internal")
    assert is_internal_host("printer.local")
    assert is_internal_host("172.18.0.2")
    assert not is_internal_host("8.8.8.8")
    assert not is_internal_host("t.me")


def test_synthetic_zone_is_served_locally() -> None:
    assert decide("https://go.fastprofit.example/").action is Action.LOCAL
    assert decide("https://fastprofit.example/start/").action is Action.LOCAL
    assert decide("https://example/").action is Action.LOCAL


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE", "post"])
def test_form_submission_methods_are_blocked(method: str) -> None:
    d = decide("https://luckyspin-win.example/register", method)
    assert d.action is Action.ABORT
    assert "формы" in d.reason


def test_get_head_options_allowed() -> None:
    for method in ("GET", "HEAD", "OPTIONS"):
        assert decide("https://site.example.org/", method).action is Action.CONTINUE


@pytest.mark.parametrize(
    "url",
    [
        "https://mc.yandex.ru/metrika/tag.js",
        "https://mc.yandex.ru/watch/96170431",
        "https://www.googletagmanager.com/gtag/js?id=G-SYNA7K2Q9P",
        "https://connect.facebook.net/en_US/fbevents.js",
        "https://www.facebook.com/tr?id=1",
    ],
)
def test_trackers_blocked(url: str) -> None:
    d = decide(url)
    assert d.action is Action.ABORT
    assert "аналитики" in d.reason
    assert decide(url, block_trackers=False).action is Action.CONTINUE


def test_internal_targets_blocked_for_subrequests() -> None:
    assert decide("http://postgres:5432/").action is Action.ABORT
    assert decide("http://127.0.0.1:8000/").action is Action.ABORT


def test_internal_schemes_and_external_switch() -> None:
    assert decide("data:image/png;base64,AAAA").action is Action.CONTINUE
    assert decide("blob:https://x.example/1").action is Action.CONTINUE
    assert decide("ftp://x.org/file").action is Action.ABORT
    assert decide("https://t.me/s/daryo", allow_external=False).action is Action.ABORT
    assert decide("https://slimfit.example/", allow_external=False).action is Action.LOCAL
