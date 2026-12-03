"""Безопасность — разделы 6.4 и 10 ТЗ."""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import re

import httpx
import pytest
from fastapi import FastAPI

from kuzatuv.core.logging import RedactingFilter, redact
from kuzatuv.core.security import (
    AdminDep,
    AuthDep,
    InspectorDep,
    Role,
    hash_phone,
    mask_phone,
    mask_phones_in_text,
    normalize_phone,
    principal_for_token,
    require_role,
)

# значения выставляет tests/conftest.py (импортировать conftest напрямую нельзя)
TEST_INSPECTOR_TOKEN = os.environ["API_TOKEN_INSPECTOR"]
TEST_ADMIN_TOKEN = os.environ["API_TOKEN_ADMIN"]
TEST_PHONE_SECRET = os.environ["PHONE_HMAC_SECRET"]


@pytest.mark.parametrize(
    "raw",
    ["+998 90 123-45-67", "998901234567", "+998(90)1234567", "90 123 45 67", "8 90 123 45 67", "+998-90-123-45-67"],
)
def test_normalize_phone(raw: str) -> None:
    assert normalize_phone(raw) == "998901234567"


@pytest.mark.parametrize("raw", ["", "12345", "+7 912 123-45-67", "+998 90 123"])
def test_normalize_phone_rejects(raw: str) -> None:
    with pytest.raises(ValueError):
        normalize_phone(raw)


def test_hash_phone_is_hmac_of_normalized_number() -> None:
    expected = hmac.new(TEST_PHONE_SECRET.encode(), b"998901234567", hashlib.sha256).hexdigest()
    assert hash_phone("+998 90 123-45-67") == expected
    assert hash_phone("90 123 45 67") == expected  # одинаковый номер в разной записи — один хеш
    assert len(expected) == 64
    assert "901234567" not in expected
    assert hash_phone("+998 90 000-00-01") != hash_phone("+998 90 000-00-02")


def test_mask_phone() -> None:
    assert mask_phone("+998 90 123-45-12") == "+998 90 ***-**-12"
    assert mask_phone("998931112233") == "+998 93 ***-**-33"


def test_mask_phones_in_text() -> None:
    text = "Звоните +998 90 123-45-67 или 998931112233!"
    assert mask_phones_in_text(text) == "Звоните +998 90 ***-**-67 или +998 93 ***-**-33!"


def test_principal_for_token() -> None:
    assert principal_for_token(TEST_INSPECTOR_TOKEN).role is Role.inspector  # type: ignore[union-attr]
    assert principal_for_token(TEST_ADMIN_TOKEN).role is Role.admin  # type: ignore[union-attr]
    assert principal_for_token("wrong") is None
    assert principal_for_token("") is None


def _demo_app() -> FastAPI:
    app = FastAPI()

    @app.get("/any")
    async def any_role(p: AuthDep) -> dict[str, str]:
        return {"user": p.user, "role": p.role}

    @app.post("/decision")
    async def decision(p: InspectorDep) -> dict[str, str]:
        return {"by": p.user}

    @app.post("/approve")
    async def approve(p: AdminDep) -> dict[str, str]:
        return {"by": p.user}

    return app


@pytest.fixture
async def demo_client():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=_demo_app()), base_url="http://t") as c:
        yield c


async def test_require_auth_401(demo_client: httpx.AsyncClient) -> None:
    r = await demo_client.get("/any")
    assert r.status_code == 401
    assert r.headers["www-authenticate"] == "Bearer"
    assert "токен" in r.json()["detail"].lower()
    r = await demo_client.get("/any", headers={"Authorization": "Bearer wrong"})
    assert r.status_code == 401
    assert r.json()["detail"] == "Недействительный токен"
    r = await demo_client.get("/any", headers={"Authorization": f"Basic {TEST_INSPECTOR_TOKEN}"})
    assert r.status_code == 401


async def test_roles(demo_client: httpx.AsyncClient, inspector_headers, admin_headers) -> None:
    r = await demo_client.get("/any", headers=inspector_headers)
    assert r.json() == {"user": "inspector", "role": "inspector"}
    # решение — только inspector
    assert (await demo_client.post("/decision", headers=inspector_headers)).status_code == 200
    r = await demo_client.post("/decision", headers=admin_headers)
    assert r.status_code == 403
    assert "inspector" in r.json()["detail"]
    assert (await demo_client.post("/decision")).status_code == 401
    # утверждение правил — только admin
    assert (await demo_client.post("/approve", headers=admin_headers)).status_code == 200
    assert (await demo_client.post("/approve", headers=inspector_headers)).status_code == 403


def test_require_role_needs_roles() -> None:
    with pytest.raises(ValueError):
        require_role()


def test_redact_logs() -> None:
    msg = f"auth Bearer {TEST_INSPECTOR_TOKEN} phone +998 90 123-45-67 secret {TEST_PHONE_SECRET}"
    out = redact(msg)
    assert TEST_INSPECTOR_TOKEN not in out
    assert TEST_PHONE_SECRET not in out
    assert "123-45-67" not in out
    assert "+998 90 ***-**-67" in out


def test_redacting_filter(caplog: pytest.LogCaptureFixture) -> None:
    logger = logging.getLogger("kuzatuv.test.redact")
    logger.addFilter(RedactingFilter())
    with caplog.at_level(logging.INFO, logger="kuzatuv.test.redact"):
        logger.info("Пост с телефоном %s и токеном %s", "+998 91 222-33-44", TEST_ADMIN_TOKEN)
    text = caplog.records[-1].getMessage()
    assert "222-33-44" not in text and TEST_ADMIN_TOKEN not in text
    assert "+998 91 ***-**-44" in text


def test_logged_exception_traceback_is_redacted(capsys: pytest.CaptureFixture[str]) -> None:
    """Раздел 10: телефоны и токены маскируются и в тексте исключения/traceback (log.exception)."""
    from kuzatuv.core.logging import setup_logging

    root = logging.getLogger()
    saved_handlers, saved_level = list(root.handlers), root.level
    try:
        setup_logging("INFO")
        log = logging.getLogger("kuzatuv.test.exc")
        try:
            raise RuntimeError(f"phone +998901234567 Bearer XXXSECRET {TEST_ADMIN_TOKEN}")
        except RuntimeError:
            log.exception("fail %s", "+998 93 111 22 33")
        log.info("stack", stack_info=True, extra={})
    finally:
        for h in list(root.handlers):
            root.removeHandler(h)
        for h in saved_handlers:
            root.addHandler(h)
        root.setLevel(saved_level)
    out = capsys.readouterr().out
    assert "RuntimeError" in out and "Traceback" in out
    assert "998901234567" not in out and "+998901234567" not in out
    assert "XXXSECRET" not in out and TEST_ADMIN_TOKEN not in out
    assert "111 22 33" not in out
    assert "+998 90 ***-**-67" in out and "Bearer ***" in out


def test_redacting_filter_masks_exc_text_for_any_formatter() -> None:
    """Фильтр сам кладёт замаскированный traceback в exc_text — его используют и чужие форматтеры."""
    record = None
    try:
        raise ValueError("тел +998 90 123 45 67")
    except ValueError:
        import sys

        record = logging.LogRecord("x", logging.ERROR, __file__, 1, "msg", None, sys.exc_info())
    assert RedactingFilter().filter(record)
    formatted = logging.Formatter().format(record)
    assert "123 45 67" not in formatted and "+998 90 ***-**-67" in formatted


def test_mask_phones_for_display() -> None:
    from kuzatuv.core.security import mask_phones_for_display as mask

    for phone in ("+998900000011", "90 000 00 11", "98.0000011", "(90) 000-00-11"):
        assert "00011" not in re.sub(r"\D", "", mask(f"Тел: {phone}"))[-5:]
    for text in ("Цена 13 500 $", "пробег 115 000 км", "Narxi 18.500$ 2013-2014", "10 000 000 so‘m"):
        assert mask(text) == text
