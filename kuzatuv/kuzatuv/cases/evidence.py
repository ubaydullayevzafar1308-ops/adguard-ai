"""Пакет доказательств по делу (раздел 7.6 п. 3 ТЗ): ZIP с ``act.json``, ``act.pdf``, исходным HTML поста,
картинками, скриншотами лендингов и ``SHA256SUMS.txt``.

Все файлы пакета, кроме ``SHA256SUMS.txt``, записываются в ``cases.evidence`` (kind + sha256); акты кладутся
в BlobStore. ``act.json``/``act.pdf`` перечисляют SHA-256 всех исходных файлов; ``SHA256SUMS.txt`` — хеши всех
файлов пакета, включая акты. После упаковки — событие ``evidence.packed.v1`` (sha256 ZIP).
"""

from __future__ import annotations

import io
import json
import logging
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from kuzatuv.core.blob import BlobError, BlobStore, get_blob_store, sha256_hex
from kuzatuv.core.db import utcnow
from kuzatuv.core.events import EVIDENCE_PACKED, publish

from .models import Evidence
from .schemas import CaseCard
from .service import get_case_card

log = logging.getLogger(__name__)

FONTS_DIR = Path(__file__).resolve().parent / "fonts"
FONT = "DejaVuSans"
FONT_BOLD = "DejaVuSans-Bold"


def sniff_ext(data: bytes) -> tuple[str, str]:
    """(расширение, content-type) по сигнатуре файла."""
    head = data[:64]
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png", "image/png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpg", "image/jpeg"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp", "image/webp"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "gif", "image/gif"
    if head.startswith(b"%PDF"):
        return "pdf", "application/pdf"
    stripped = head.lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    if stripped.startswith((b"<!doctype html", b"<html", b"<head", b"<body", b"<div", b"<meta", b"<!--", b"<")):
        return "html", "text/html; charset=utf-8"
    if stripped.startswith((b"{", b"[")):
        return "json", "application/json"
    return "bin", "application/octet-stream"


@dataclass
class _File:
    name: str
    data: bytes
    kind: str | None  # kind для cases.evidence (None — служебный файл)
    sha256: str = field(init=False)

    def __post_init__(self) -> None:
        self.sha256 = sha256_hex(self.data)


@dataclass
class PackResult:
    zip_bytes: bytes
    sha256: str
    filename: str
    files: list[dict[str, Any]]


# =========================================================================== PDF


_fonts_ready = False


def _register_fonts() -> tuple[str, str]:
    global _fonts_ready
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    if not _fonts_ready:
        regular, bold = FONTS_DIR / "DejaVuSans.ttf", FONTS_DIR / "DejaVuSans-Bold.ttf"
        if not regular.exists():  # pragma: no cover — шрифт лежит в пакете
            log.warning("Шрифт %s не найден — кириллица в PDF может не отображаться", regular)
            return "Helvetica", "Helvetica-Bold"
        pdfmetrics.registerFont(TTFont(FONT, str(regular)))
        pdfmetrics.registerFont(TTFont(FONT_BOLD, str(bold if bold.exists() else regular)))
        _fonts_ready = True
    return FONT, FONT_BOLD


def _p(text: Any, style: Any) -> Any:
    from reportlab.platypus import Paragraph

    s = "—" if text is None or text == "" else str(text)
    return Paragraph(escape(s).replace("\n", "<br/>"), style)


def render_pdf(act: dict[str, Any]) -> bytes:
    """Акт в PDF (reportlab, DejaVuSans — кириллица и узбекская латиница)."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import SimpleDocTemplate, Spacer, Table, TableStyle

    regular, bold = _register_fonts()
    base = ParagraphStyle("base", fontName=regular, fontSize=9.5, leading=12.5)
    small = ParagraphStyle("small", parent=base, fontSize=7.5, leading=9.5)
    h1 = ParagraphStyle("h1", parent=base, fontName=bold, fontSize=14, leading=18, spaceAfter=6)
    h2 = ParagraphStyle("h2", parent=base, fontName=bold, fontSize=11, leading=14, spaceBefore=8, spaceAfter=4)

    def table(rows: list[list[Any]], widths: list[float], header: bool = True) -> Table:
        t = Table(rows, colWidths=widths, repeatRows=1 if header else 0)
        style = [
            ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 3),
            ("RIGHTPADDING", (0, 0), (-1, -1), 3),
        ]
        if header:
            style.append(("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eeeeee")))
        t.setStyle(TableStyle(style))
        return t

    case, post, signal = act.get("case") or {}, act.get("post") or {}, act.get("signal") or {}
    story: list[Any] = [
        _p("Акт фиксации признаков нарушения законодательства о рекламе", h1),
        _p(f"Дело № {case.get('id')} · сформирован {act.get('packed_at')} · {act.get('packed_by')}", base),
        _p(
            "Документ сформирован автоматически системой Mentalista. Балл — сигнал для проверки, а не вывод о "
            "нарушении; решение принимает инспектор.",
            small,
        ),
        _p("1. Что и где", h2),
        table(
            [
                [_p("Канал", base), _p(f"@{post.get('channel')} {post.get('channel_title') or ''}", base)],
                [_p("Ссылка", base), _p(post.get("url"), base)],
                [_p("Опубликован", base), _p(post.get("published_at"), base)],
                [_p("Просмотры", base), _p(post.get("views"), base)],
                [_p("Пометка «реклама»", base), _p("есть" if post.get("has_reklama_mark") else "нет", base)],
                [_p("Пост удалён", base), _p("да" if post.get("deleted") else "нет", base)],
                [_p("Статус дела", base), _p(case.get("status"), base)],
            ],
            [40 * mm, 130 * mm],
            header=False,
        ),
        _p("Текст поста", h2),
        _p(post.get("text") or "—", base),
        _p("2. Сигнал", h2),
        _p(
            f"Балл {signal.get('score')} из 100 · статус {signal.get('status')} · "
            f"версия набора правил {signal.get('rule_set_version') or '—'} · сигнал № {signal.get('id') or '—'}",
            base,
        ),
    ]
    feats = signal.get("features") or []
    if feats:
        rows = [[_p("Признак", base), _p("Вес", base), _p("Фрагмент", base), _p("Источник", base)]]
        for f in feats:
            src = f.get("source") or "text"
            if src == "ocr" and f.get("bbox"):
                src = f"OCR {f.get('bbox')}"
            rows.append(
                [_p(f.get("title"), base), _p(f.get("weight"), base), _p(f.get("fragment"), base), _p(src, small)]
            )
        story.append(table(rows, [52 * mm, 12 * mm, 70 * mm, 36 * mm]))
    story.append(_p("3. Нормы закона", h2))
    legal = act.get("legal_texts") or []
    if not legal:
        story.append(_p("—", base))
    for lt in legal:
        head = " · ".join(str(x) for x in (lt.get("law"), lt.get("article"), lt.get("part")) if x)
        story.append(_p(head, ParagraphStyle("lt", parent=base, fontName=bold)))
        story.append(_p(f"«{lt.get('text')}»", base))
        story.append(_p(lt.get("url"), small))
        story.append(Spacer(1, 3))
    domains = act.get("domains") or []
    if domains:
        story.append(_p("4. Домены", h2))
        rows = [[_p("Домен", base), _p("Статус", base), _p("Цепочка редиректов", base)]]
        for d in domains:
            rows.append(
                [
                    _p(d.get("domain"), base),
                    _p(d.get("status") or "—", base),
                    _p(" → ".join(d.get("redirect_chain") or []), small),
                ]
            )
        story.append(table(rows, [50 * mm, 30 * mm, 90 * mm]))
    decisions = act.get("decisions") or []
    if decisions:
        story.append(_p("5. Решения инспектора", h2))
        for d in decisions:
            story.append(
                _p(f"{d.get('decided_at')} · {d.get('decided_by')}: {d.get('decision')} — {d.get('reason')}", base)
            )
    story.append(_p("6. Файлы пакета и SHA-256", h2))
    rows = [[_p("Файл", small), _p("Вид", small), _p("SHA-256", small)]]
    for f in act.get("files") or []:
        rows.append([_p(f.get("name"), small), _p(f.get("kind"), small), _p(f.get("sha256"), small)])
    story.append(table(rows, [55 * mm, 25 * mm, 90 * mm]))
    if act.get("missing_files"):
        story.append(_p("Не найдены в хранилище: " + ", ".join(act["missing_files"]), small))

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=20 * mm,
        rightMargin=20 * mm,
        topMargin=16 * mm,
        bottomMargin=16 * mm,
        title=f"Mentalista — акт по делу {case.get('id')}",
        author="Mentalista",
    )
    doc.build(story)
    return buf.getvalue()


# =========================================================================== пакет


def _iso(v: Any) -> Any:
    return v.isoformat() if isinstance(v, datetime) else v


async def _blob(store: BlobStore, sha: str | None, missing: list[str]) -> bytes | None:
    if not sha:
        return None
    try:
        return await store.get(sha)
    except (BlobError, ValueError) as exc:
        log.warning("Пакет доказательств: файл %s недоступен (%s)", sha[:12], type(exc).__name__)
        missing.append(sha)
        return None


def _safe(name: str) -> str:
    return "".join(c if c.isalnum() or c in "-._" else "_" for c in name)[:80] or "file"


def build_act(
    card: CaseCard, files: list[_File], missing: list[str], packed_by: str, packed_at: datetime
) -> dict[str, Any]:
    post = card.post.model_dump(mode="json") if card.post else {}
    signal = card.signal.model_dump(mode="json") if card.signal else {}
    for f in signal.get("features") or []:
        f.pop("matches", None)
    return {
        "act_version": 1,
        "packed_at": packed_at.isoformat(),
        "packed_by": packed_by,
        "case": card.case.model_dump(mode="json"),
        "post": post,
        "signal": signal,
        "legal_texts": [lt.model_dump(mode="json") for lt in card.legal_texts],
        "domains": [d.model_dump(mode="json") for d in card.domains],
        "cluster": (
            {
                "id": card.cluster.id,
                "confidence": card.cluster.confidence,
                "top_hypothesis": card.cluster.top_hypothesis,
            }
            if card.cluster
            else None
        ),
        "decisions": [d.model_dump(mode="json") for d in card.decisions],
        "files": [{"name": f.name, "kind": f.kind, "sha256": f.sha256, "size": len(f.data)} for f in files],
        "missing_files": missing,
        "hash_algorithm": "SHA-256",
    }


async def pack_evidence(
    session: AsyncSession, case_id: int, packed_by: str, store: BlobStore | None = None
) -> PackResult | None:
    """Собрать ZIP-пакет доказательств по делу. None — дела нет."""
    card = await get_case_card(session, case_id)
    if card is None:
        return None
    store = store or get_blob_store()
    missing: list[str] = []
    sources: list[_File] = []
    if card.post is not None:
        html = await _blob(store, card.post.html_sha256, missing)
        if html is not None:
            sources.append(_File("source/post.html", html, "post_html"))
        for i, sha in enumerate(dict.fromkeys(card.post.media), start=1):
            data = await _blob(store, sha, missing)
            if data is not None:
                ext, _ = sniff_ext(data)
                sources.append(_File(f"images/{i:02d}_{sha[:16]}.{ext}", data, "image"))
    for d in card.domains:
        data = await _blob(store, d.screenshot_sha256, missing)
        if data is not None:
            ext, _ = sniff_ext(data)
            sources.append(
                _File(f"screenshots/{_safe(d.domain)}_{d.screenshot_sha256[:16]}.{ext}", data, "landing_screenshot")
            )  # type: ignore[index]

    packed_at = utcnow()
    act = build_act(card, sources, missing, packed_by, packed_at)
    act_json = json.dumps(act, ensure_ascii=False, indent=2, default=_iso).encode("utf-8")
    act_pdf = render_pdf(act)
    files = [_File("act.json", act_json, "act_json"), _File("act.pdf", act_pdf, "act_pdf"), *sources]
    await store.put(act_json, "application/json")
    await store.put(act_pdf, "application/pdf")
    sums = "".join(f"{f.sha256}  {f.name}\n" for f in files).encode("utf-8")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for f in files:
            zf.writestr(f.name, f.data)
        zf.writestr("SHA256SUMS.txt", sums)
    zip_bytes = buf.getvalue()
    zip_sha = sha256_hex(zip_bytes)

    for f in files:
        await session.execute(
            pg_insert(Evidence)
            .values(case_id=case_id, kind=f.kind, sha256=f.sha256, name=f.name, captured_at=packed_at)
            .on_conflict_do_nothing(index_elements=[Evidence.case_id, Evidence.kind, Evidence.sha256])
        )
    await publish(session, EVIDENCE_PACKED, f"case/{case_id}", {"case_id": case_id, "sha256": zip_sha})
    return PackResult(
        zip_bytes=zip_bytes,
        sha256=zip_sha,
        filename=f"kuzatuv_case_{case_id}_evidence.zip",
        files=[{"name": f.name, "kind": f.kind, "sha256": f.sha256, "size": len(f.data)} for f in files],
    )
