"""Поток OLX: публичные объявления olx.uz по списку поисковых фраз (``data/seeds/collector/olx_queries.json``).

* Только открытый список объявлений ``/api/v1/offers/`` — без входа, cookies и запросов к закрытым robots.txt путям
  (поиск HTML, просмотры, контакты). Лимит запросов, пауза при 429; при 403 или проверке «вы не робот» опрос
  останавливается до следующего раза: обходить защиту нельзя.
* Не сохраняем имя продавца, его номер в OLX, адрес, город и координаты (раздел 7.5 ТЗ): они не попадают ни в текст, ни
  в ссылки, ни в доказательство. Телефон может остаться только внутри текста самого объявления.
* Объявление — отдельный выключенный «канал» ``olx-<id>``: общий канал на весь OLX слепил бы в графе чужих продавцов.
"""

from __future__ import annotations

import asyncio
import html as html_lib
import json
import logging
import os
import random
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from kuzatuv.core.blob import get_blob_store
from kuzatuv.core.db import utcnow
from kuzatuv.core.ports import BlobStore

from . import service
from .client import BACKOFF_429, MAX_IMAGE_BYTES, TIMEOUT, RateLimiter, SleepFunc, StopRequested, _no_cookies
from .models import Channel, Post
from .parser import ParsedPost, extract_mentions
from .sources import OLX_PREFIX, is_source_enabled

log = logging.getLogger(__name__)

SOURCE = "olx"
API_URL = "https://www.olx.uz/api/v1/offers/"
USER_AGENT = "KuzatuvBot/1.0"
#: запросов к OLX в минуту (список объявлений); картинки — отдельный лимит
MAX_RPM = 12
IMAGE_RPM = 60
PAGE_SIZE = 40
MAX_IMAGES = 3
#: новых объявлений за один опрос: разбор картинок медленный, очередь не должна распухать
MAX_NEW_PER_POLL = 60
IMAGE_HOST_SUFFIX = ".olxcdn.com"
IMAGE_SIZE = "1000x1000"
QUERIES_FILE = Path(__file__).resolve().parents[2] / "data" / "seeds" / "collector" / "olx_queries.json"

_TAG_RE = re.compile(r"<[^>]+>")
_BREAK_RE = re.compile(r"<\s*(?:br|/p|/div|/li)[^>]*>", re.IGNORECASE)
_URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)


class OlxBlockedError(Exception):
    """OLX отказал (403 или проверка «вы не робот»). Не обходим, ждём следующего опроса."""


class OlxPost(ParsedPost):
    """Объявление на доске объявлений — само по себе реклама, поэтому пометка «реклама» не требуется."""

    @property
    def has_reklama_mark(self) -> bool:
        return True


@dataclass(slots=True)
class OlxReport:
    queries: int = 0
    seen: int = 0
    created: int = 0
    skipped: int = 0
    errors: int = 0
    blocked: bool = False
    post_ids: list[int] = field(default_factory=list)


# --------------------------------------------------------------------------- разбор


def channel_username(offer_id: int) -> str:
    return f"{OLX_PREFIX}{offer_id}"


def plain_text(value: str | None) -> str:
    text = html_lib.unescape(_TAG_RE.sub("", _BREAK_RE.sub("\n", value or "")))
    return re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]+", " ", text)).strip()


def _price(offer: Mapping[str, Any]) -> str | None:
    for param in offer.get("params") or []:
        if param.get("key") == "price":
            value = param.get("value") or {}
            if value.get("label"):
                return str(value["label"])
            if value.get("value"):
                return f"{value['value']} {value.get('currency') or ''}".strip()
    return None


def _photos(offer: Mapping[str, Any]) -> list[str]:
    urls = []
    for photo in (offer.get("photos") or [])[:MAX_IMAGES]:
        url = re.sub(r"\{width\}x\{height\}", IMAGE_SIZE, str(photo.get("link") or ""))
        if allowed_image(url):
            urls.append(url)
    return urls


def allowed_image(url: str) -> bool:
    parts = urlparse(url)
    return parts.scheme == "https" and (parts.hostname or "").endswith(IMAGE_HOST_SUFFIX)


def parse_offer(offer: Mapping[str, Any]) -> OlxPost | None:
    """Объявление OLX → пост. ``None`` — не активное или без текста. Данные продавца отбрасываются здесь."""
    try:
        offer_id = int(offer["id"])
    except (KeyError, TypeError, ValueError):
        return None
    url = str(offer.get("url") or "")
    title = plain_text(offer.get("title"))
    body = plain_text(offer.get("description"))
    host = urlparse(url).hostname or ""
    if offer.get("status") != "active" or not (title or body) or not (host == "olx.uz" or host.endswith(".olx.uz")):
        return None
    price = _price(offer)
    text = "\n\n".join(p for p in (title, body, f"Цена: {price}" if price else None) if p)
    created = _parse_time(offer.get("created_time"))
    links = list(dict.fromkeys([url, *(u.rstrip(".,);") for u in _URL_RE.findall(body))]))
    images = _photos(offer)
    evidence = (
        f'<article data-olx-id="{offer_id}"><h1>{html_lib.escape(title)}</h1>'
        f"<p>{html_lib.escape(body).replace(chr(10), '<br>')}</p><p>{html_lib.escape(price or '')}</p>"
        f"<time>{html_lib.escape(str(offer.get('created_time') or ''))}</time>"
        f'<a href="{html_lib.escape(url)}">{html_lib.escape(url)}</a></article>'
    )
    return OlxPost(
        username=channel_username(offer_id),
        message_id=offer_id,
        published_at=created,
        text_raw=text,
        html=evidence,
        views=None,
        links=links,
        mentions=extract_mentions(text, links[1:]),
        image_urls=images,
    )


def _parse_time(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


# --------------------------------------------------------------------------- клиент


class OlxClient:
    """Запросы к OLX: без cookies и входа, с лимитом и остановкой при отказе."""

    def __init__(
        self,
        *,
        max_rpm: int = MAX_RPM,
        stop: asyncio.Event | None = None,
        sleep: SleepFunc = asyncio.sleep,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._stop = stop
        self._sleep = sleep
        self._limit = RateLimiter(max_rpm, sleep=self._wait)
        self._image_limit = RateLimiter(IMAGE_RPM, sleep=self._wait)
        self._http = httpx.AsyncClient(
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
            cookies=_no_cookies(),
            timeout=TIMEOUT,
            transport=transport,
            follow_redirects=False,
        )

    async def __aenter__(self) -> OlxClient:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _wait(self, seconds: float) -> None:
        if self._stop is not None and self._stop.is_set():
            raise StopRequested
        await self._sleep(seconds)

    async def search(self, query: str, *, limit: int = PAGE_SIZE) -> list[dict[str, Any]]:
        """Первая страница объявлений по фразе. 429 — пауза и повтор; 403 и прочие отказы — ``OlxBlockedError``."""
        for pause in (*BACKOFF_429, None):
            await self._limit.acquire()
            await self._wait(random.uniform(0, 2))
            resp = await self._http.get(API_URL, params={"offset": 0, "limit": limit, "query": query})
            if resp.status_code == 429 and pause is not None:
                log.warning("OLX ответил 429 — пауза %d с", int(pause))
                await self._wait(pause)
                continue
            if resp.status_code != 200 or "json" not in resp.headers.get("content-type", ""):
                raise OlxBlockedError(f"OLX ответил {resp.status_code} ({resp.headers.get('content-type', '')})")
            return list(resp.json().get("data") or [])
        raise OlxBlockedError("OLX продолжает отвечать 429")

    async def fetch_image(self, url: str) -> bytes | None:
        if not allowed_image(url):
            return None
        await self._image_limit.acquire()
        resp = await self._http.get(url, headers={"Accept": "image/*"})
        if resp.status_code != 200 or len(resp.content) > MAX_IMAGE_BYTES:
            return None
        return resp.content


# --------------------------------------------------------------------------- сохранение и опрос


def load_queries(path: Path | None = None) -> list[str]:
    data = json.loads((path or QUERIES_FILE).read_text("utf-8"))
    return list(dict.fromkeys(q.strip() for group in data["groups"] for q in group["queries"] if q.strip()))


async def known_offer_ids(session: AsyncSession, ids: Sequence[int]) -> set[int]:
    if not ids:
        return set()
    stmt = (
        select(Post.message_id)
        .join(Channel, Channel.id == Post.channel_id)
        .where(Channel.username.in_([channel_username(i) for i in ids]))
    )
    return {int(x) for x in (await session.execute(stmt)).scalars()}


async def save_post(
    session: AsyncSession,
    post: OlxPost,
    *,
    images: Mapping[str, bytes] | None = None,
    store: BlobStore | None = None,
    fetched_at: datetime | None = None,
) -> service.IngestReport:
    """Сохранить объявление и опубликовать ``post.captured.v1`` (повтор дублей не создаёт)."""
    title = post.text_raw.split("\n", 1)[0][:120]
    await session.execute(
        pg_insert(Channel)
        .values(
            username=post.username,
            title=f"OLX · {title}",
            priority="cold",
            enabled=False,
            source=SOURCE,
            last_polled_at=utcnow(),
        )
        .on_conflict_do_nothing(index_elements=[Channel.username])
    )
    channel = (await session.execute(select(Channel).where(Channel.username == post.username))).scalar_one()
    report = service.IngestReport(channel_id=channel.id, username=channel.username)
    await service._upsert_posts(
        session,
        channel,
        [post],
        fetched_at or utcnow(),
        store=store or get_blob_store(),
        images=images,
        image_loader=None,
        report=report,
    )
    return report


async def _mark_seen(sessionmaker: async_sessionmaker[AsyncSession], usernames: Sequence[str]) -> None:
    """Отметить время опроса у уже известных объявлений (показывается в «Потоках»)."""
    if usernames:
        async with sessionmaker() as session, session.begin():
            await session.execute(
                update(Channel).where(Channel.username.in_(list(usernames))).values(last_polled_at=utcnow())
            )


def poll_interval_minutes() -> int:
    try:
        return max(5, int(os.environ.get("OLX_POLL_MINUTES") or 60))
    except ValueError:
        return 60


async def poll_olx(
    sessionmaker: async_sessionmaker[AsyncSession],
    *,
    stop: asyncio.Event | None = None,
    client: OlxClient | None = None,
    queries: Sequence[str] | None = None,
    max_new: int = MAX_NEW_PER_POLL,
) -> OlxReport:
    """Один опрос OLX: новые объявления по всем фразам. Если поток выключен в «Потоках», запросов нет."""
    report = OlxReport()
    async with sessionmaker() as session:
        if not await is_source_enabled(session, SOURCE):
            return report
    own = client is None
    olx = client or OlxClient(stop=stop)
    # в каждом опросе фразы идут в новом порядке: при нехватке лимита не обделяются одни и те же
    phrases = list(queries if queries is not None else load_queries())
    random.shuffle(phrases)
    try:
        for phrase in phrases:
            if (stop is not None and stop.is_set()) or report.created >= max_new:
                break
            offers = await olx.search(phrase)
            report.queries += 1
            posts = {p.message_id: p for p in (parse_offer(o) for o in offers) if p is not None}
            report.seen += len(posts)
            async with sessionmaker() as session:
                known = await known_offer_ids(session, list(posts))
            if posts:
                await _mark_seen(sessionmaker, [p.username for p in posts.values() if p.message_id in known])
            for offer_id, post in posts.items():
                if offer_id in known:
                    report.skipped += 1
                    continue
                if report.created >= max_new:
                    break
                try:
                    images = {u: d for u in post.image_urls if (d := await olx.fetch_image(u))}
                    async with sessionmaker() as session, session.begin():
                        saved = await save_post(session, post, images=images)
                    report.created += saved.created
                    report.post_ids += saved.created_ids
                except (StopRequested, OlxBlockedError):
                    raise
                except Exception:
                    report.errors += 1
                    log.exception("Не удалось сохранить объявление OLX %s", offer_id)
    except StopRequested:
        log.info("Опрос OLX прерван сигналом остановки")
    except (OlxBlockedError, httpx.HTTPError) as exc:
        report.blocked = True
        log.warning("Опрос OLX остановлен до следующего раза: %s", exc)
    finally:
        if own:
            await olx.aclose()
    log.info(
        "OLX: запросов %d, объявлений %d, новых %d, ошибок %d",
        report.queries,
        report.seen,
        report.created,
        report.errors,
    )
    return report
