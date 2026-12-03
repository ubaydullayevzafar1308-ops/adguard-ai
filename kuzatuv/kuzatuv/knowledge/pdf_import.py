"""Загрузка закона из PDF в базу знаний.

PDF → текст → статьи («Статья 46. …», «46-модда. …») → ``knowledge.legal_texts``. Повторная загрузка того же закона
дублей не создаёт: документ узнаётся по номеру на lex.uz или по названию. Баллы постов загрузка не меняет —
для этого нужны правила, их утверждает человек. Документ без статей (письмо, разъяснение) сохраняется
по страницам.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import PurePath

from pypdf import PdfReader
from pypdf.errors import PyPdfError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from kuzatuv.core.db import utcnow

from .models import LegalText, Rule
from .schemas import LegalImportReport, LegalTextRef, validate_source_url

MAX_PDF_BYTES = 20 * 1024 * 1024
MAX_PAGES = 400

HEADING_RE = re.compile(
    r"^[ \t]*(?:Статья[ \t]+(?P<ru>\d+)[ \t]*\.|(?P<uz>\d+)[ \t]*[-–]?[ \t]*(?:модда|modda)[ \t]*\.)"
    r"[ \t]*(?P<title>[^\n]*)$",
    re.IGNORECASE | re.MULTILINE,
)
#: заголовок следующей главы стоит перед статьёй и к предыдущей не относится
CHAPTER_RE = re.compile(r"^[ \t]*(?:Глава[ \t]+\d+|\d+[-–](?:боб|bob))[ \t]*\.", re.IGNORECASE | re.MULTILINE)
LEX_DOC_RE = re.compile(r"https?://(?:[a-z0-9-]+\.)*lex\.uz/[^\s\"'<>)\]]*?docs/-?(\d+)", re.IGNORECASE)


@dataclass
class ParsedPdf:
    pages: list[str]
    title: str = ""
    links: list[str] = field(default_factory=list)


@dataclass
class Item:
    key: str
    article: str
    text: str


def _read(data: bytes) -> ParsedPdf:
    if not data.startswith(b"%PDF"):
        raise ValueError("Это не PDF-файл")
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            raise ValueError("PDF защищён паролем")
        if len(reader.pages) > MAX_PAGES:
            raise ValueError(f"В PDF больше {MAX_PAGES} страниц")
        pages = [page.extract_text() or "" for page in reader.pages]
        links = [
            str(uri)
            for page in reader.pages
            for annot in page.get("/Annots") or []
            if (action := annot.get_object().get("/A")) and (uri := action.get_object().get("/URI"))
        ]
        title = str((reader.metadata and reader.metadata.title) or "").strip()
    except PyPdfError as exc:
        raise ValueError("Не удалось прочитать PDF: файл повреждён") from exc
    if sum(len(re.sub(r"\W", "", p)) for p in pages) < 40:
        raise ValueError("В PDF нет текста — похоже, это скан. Загрузите PDF с текстом")
    return ParsedPdf(pages=_drop_headers(pages), title=title, links=links)


def _drop_headers(pages: list[str]) -> list[str]:
    """Колонтитулы и номера страниц: строки, которые повторяются на большинстве страниц."""
    lines = [[ln.strip() for ln in p.splitlines()] for p in pages]
    seen = Counter(ln for page in lines for ln in set(page) if ln)
    limit = max(3, len(pages) // 2 + 1)
    return ["\n".join(ln for ln in page if ln and not ln.isdigit() and seen[ln] < limit) for page in lines]


def _join(body: str) -> str:
    """Склеить переносы строк: новый абзац начинается только после завершённого."""
    out = ""
    for ln in filter(None, (x.strip() for x in body.splitlines())):
        out += ("\n" if out and out[-1] in ".;:!?" else " " if out else "") + ln
    return out


def split_articles(pages: list[str]) -> list[Item]:
    text = "\n".join(pages)
    marks = list(HEADING_RE.finditer(text))
    best: dict[str, Item] = {}
    for m, nxt in zip(marks, [*marks[1:], None], strict=False):
        num = m["ru"] or m["uz"]
        name = f"Статья {num}" if m["ru"] else f"{num}-модда"
        title = m["title"].strip()
        lines = CHAPTER_RE.split(text[m.end() : nxt.start() if nxt else len(text)])[0].strip().splitlines()
        while title and lines and lines[0][:1].islower():  # длинное название перенесено на новую строку
            title += " " + lines.pop(0).strip()
        body = _join("\n".join(lines))
        item = Item(key=num, article=f"{name}. {title}" if title else name, text=body)
        # в оглавлении статья встречается без текста: берём вхождение с самым длинным текстом
        if body and (num not in best or len(body) > len(best[num].text)):
            best[num] = item
    if len(best) >= 2:
        return list(best.values())
    return [Item(f"p{i}", f"Страница {i}", t) for i, p in enumerate(pages, 1) if (t := _join(p))]


def _norm(value: str) -> str:
    return re.sub(r"[^0-9a-zа-яўқғҳ]+", "", value.lower().replace("ё", "е"))


def _quote_found(quote: str, text: str) -> bool:
    parts = re.split(r"\[…\]|(?<=[.;])\s", quote)
    return all(_norm(p) in text for p in parts if _norm(p))


def plural(n: int, one: str, few: str, many: str) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return one
    return few if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else many


async def import_pdf(
    session: AsyncSession, data: bytes, *, filename: str = "", law: str | None = None, url: str | None = None
) -> LegalImportReport:
    """Разобрать PDF и пополнить базу знаний. Ошибки (``ValueError``) — понятным текстом для пользователя."""
    pdf = await asyncio.to_thread(_read, data)
    link = validate_source_url(url)
    if not link:  # ссылка из файла; длинная ссылка в тексте может быть перенесена на новую строку
        source = " ".join([*pdf.links, *pdf.pages])
        found = LEX_DOC_RE.search(source) or LEX_DOC_RE.search(source.replace("\n", ""))
        link = found.group(0) if found else ""
    name = (law or "").strip() or pdf.title or PurePath(filename).stem or "Документ без названия"
    # документ узнаём по номеру на lex.uz, остальные — по названию: повторная загрузка обновляет, а не дублирует
    lex = LEX_DOC_RE.search(link)
    doc = f"lex{lex.group(1)}" if lex else "doc" + hashlib.sha256(name.lower().encode()).hexdigest()[:12]

    items = split_articles(pdf.pages)
    prefix = f"{doc}_"
    stored = {
        r.code: r
        for r in (await session.scalars(select(LegalText).where(LegalText.code.startswith(prefix, autoescape=True))))
    }
    added = changed = same = 0
    now = utcnow()
    for item in items:
        row = stored.get(prefix + item.key)
        if row is None:
            session.add(LegalText(code=prefix + item.key, law=name, article=item.article, text=item.text, url=link))
            added += 1
        elif _norm(row.text) == _norm(item.text):
            same += 1
        else:
            row.text, row.article, row.law, row.url = item.text, item.article, name, link
            row.verified, row.updated_at = False, now
            changed += 1

    # цитаты, на которые ссылаются правила: есть ли их текст в новой редакции той же статьи
    body = {i.key: _norm(i.text) for i in items}
    quotes = await session.scalars(
        select(LegalText)
        .where(
            LegalText.url.op("~")(rf"docs/-?{lex.group(1) if lex else 'нет'}(\D|$)"),
            LegalText.id.in_(select(Rule.legal_text_id).where(Rule.status == "active")),
        )
        .order_by(LegalText.id)
    )
    stale = []
    for q in quotes:
        num = re.search(r"\d+", q.article)
        text = body.get(num.group(0)) if num else None
        if not (q.code or "").startswith(prefix) and text is not None and not _quote_found(q.text, text):
            stale.append(LegalTextRef.model_validate(q))
    await session.flush()

    total = len(items)
    kind = ("статья", "статьи", "статей") if not items[0].key.startswith("p") else ("страница", "страницы", "страниц")
    if added or changed:
        message = f"База знаний дополнена: «{name}», {total} {plural(total, *kind)}"
    else:
        message = f"Этот документ уже есть в базе знаний без изменений: «{name}»"
    return LegalImportReport(
        message=message,
        law=name,
        url=link,
        total=total,
        added=added,
        changed=changed,
        unchanged=same,
        quotes_to_check=stale,
    )
