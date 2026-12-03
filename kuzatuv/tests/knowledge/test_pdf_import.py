"""Загрузка закона из PDF: статьи, повторная загрузка, устаревшие цитаты, понятные ошибки."""

from __future__ import annotations

import io
from pathlib import Path

from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate

import kuzatuv.cases

URL = "https://lex.uz/ru/docs/9999001"
pdfmetrics.registerFont(TTFont("DJ", str(Path(kuzatuv.cases.__file__).parent / "fonts" / "DejaVuSans.ttf")))


def _pdf(*lines: str) -> bytes:
    buf = io.BytesIO()
    style = ParagraphStyle("p", fontName="DJ", fontSize=11, leading=15)
    SimpleDocTemplate(buf, title="О тестовой рекламе").build([Paragraph(x, style) for x in lines])
    return buf.getvalue()


async def _send(client, headers, data: bytes, **form):
    return await client.post(
        "/v1/legal-texts/import", headers=headers, files={"file": ("law.pdf", data, "application/pdf")}, data=form
    )


async def test_import_articles_and_reimport(client, inspector_headers) -> None:
    first = _pdf(
        "Статья 1. Цель", "Настоящий закон регулирует рекламу.", "Статья 2. Запрет", "Реклама казино запрещена."
    )
    r = await _send(client, inspector_headers, first, url=URL)
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["total"], body["added"], body["changed"]) == (2, 2, 0)
    assert body["message"].startswith("База знаний дополнена: «О тестовой рекламе», 2 статьи")

    again = (await _send(client, inspector_headers, first, url=URL)).json()
    assert (again["added"], again["unchanged"]) == (0, 2)
    assert "уже есть" in again["message"]

    second = _pdf(
        "Статья 1. Цель", "Настоящий закон регулирует рекламу.", "Статья 2. Запрет", "Запрещена и реклама ставок."
    )
    assert (await _send(client, inspector_headers, second, url=URL)).json()["changed"] == 1

    hits = (await client.get("/v1/legal-texts/search", params={"q": "ставок"}, headers=inspector_headers)).json()
    assert any(h["article"].startswith("Статья 2") and h["url"] == URL for h in hits)


async def test_documents_from_any_source(client, inspector_headers) -> None:
    """Ссылка не обязательна: приказ, разъяснение или реестр загружаются просто файлом."""
    plain = _pdf("Разъяснение по рекламе туров. В этом документе нет статей, но есть текст.")
    first = (await _send(client, inspector_headers, plain, law="Разъяснение о турах")).json()
    assert first["added"] == 1 and first["url"] == "" and "1 страница" in first["message"]
    again = (await _send(client, inspector_headers, plain, law="Разъяснение о турах")).json()
    assert again["added"] == 0 and again["unchanged"] == 1  # узнали по названию
    linked = _pdf("Разъяснение без статей, источник https://lex.uz/ru/docs/9999002 и ещё немного текста.")
    assert (await _send(client, inspector_headers, linked)).json()["url"].endswith("9999002")

    docs = (await client.get("/v1/documents", headers=inspector_headers)).json()
    assert {"title": "Разъяснение о турах", "url": "", "items": 1}.items() <= next(
        d for d in docs if d["title"] == "Разъяснение о турах"
    ).items()


async def test_not_a_pdf(client, inspector_headers) -> None:
    r = await _send(client, inspector_headers, b"hello", url=URL)
    assert r.status_code == 422 and "не PDF" in r.json()["detail"]
