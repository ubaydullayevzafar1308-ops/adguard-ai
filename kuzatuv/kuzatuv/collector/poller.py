"""Опрос каналов, история, перепроверки и пропуски — один «тик» воркера (раздел 7.1 ТЗ, этапы M1, M10).

Контракт с ``kuzatuv/workers/collector.py``::

    async def poll_due_channels(sessionmaker, *, settings, stop: asyncio.Event) -> int

Тик:

1. каналы «к опросу» (``hot`` — раз в ``POLL_HOT_MINUTES``, ``cold`` — раз в ``POLL_COLD_MINUTES``);
   для каждого ``GET t.me/s/<username>``, при необходимости история ``?before=<min id>``;
   картинки новых постов скачиваются до транзакции, затем страница сохраняется (``service.ingest_page``);
2. перепроверки через 1/24/48 ч (``?embed=1``) — ``service.posts_due_for_recheck`` / ``apply_embed_check``;
3. пропуски в номерах ``a < k < b`` — embed для ``k`` — ``service.find_gaps`` / ``resolve_gap``.

Все запросы к t.me идут через один :class:`~kuzatuv.collector.client.TmeClient`: общий лимит ``TME_MAX_RPM``,
случайная задержка 0–3 с, пауза 60 → 120 → 300 с на 429. Каждый канал/пост — своя транзакция: ошибка одного
не откатывает остальные.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from kuzatuv.core.db import utcnow

from . import service
from .client import StopRequested, TmeClient, TmeRateLimitedError
from .parser import ChannelPage, EmbedParseError, parse_channel_page, parse_embed

log = logging.getLogger(__name__)

#: Сколько страниц истории (``?before=``) догружать для нового канала (≈20 постов на страницу).
INITIAL_HISTORY_PAGES = 2
#: Сколько страниц догружать, если с прошлого опроса вышло больше постов, чем помещается на страницу.
MAX_CATCHUP_PAGES = 5
RECHECKS_PER_TICK = 30
GAP_CHECKS_PER_TICK = 10


@dataclass
class TickStats:
    channels: int = 0
    pages: int = 0
    created: int = 0
    edited: int = 0
    rechecks: dict[str, int] = field(default_factory=dict)
    gaps: dict[str, int] = field(default_factory=dict)
    errors: int = 0


async def _prefetch_images(client: TmeClient, page: ChannelPage, wanted: set[int]) -> dict[str, bytes]:
    images: dict[str, bytes] = {}
    for post in page.posts:
        if post.message_id not in wanted:
            continue
        for url in post.image_urls:
            if url in images or url.startswith("data:"):
                continue
            data = await client.fetch_image(url)
            if data:
                images[url] = data
    return images


async def _save_page(
    sessionmaker: async_sessionmaker[AsyncSession],
    client: TmeClient,
    channel: service.ChannelOut,
    page: ChannelPage,
    fetched_at: Any,
) -> service.IngestReport:
    async with sessionmaker() as session:
        new_ids = await service.unknown_message_ids(session, channel.id, [p.message_id for p in page.posts])
    images = await _prefetch_images(client, page, new_ids)
    async with sessionmaker() as session, session.begin():
        return await service.ingest_page(session, channel.username, page, fetched_at, images=images)


async def poll_channel(
    sessionmaker: async_sessionmaker[AsyncSession],
    client: TmeClient,
    channel: service.ChannelOut,
    *,
    stats: TickStats | None = None,
    initial_pages: int = INITIAL_HISTORY_PAGES,
    max_catchup_pages: int = MAX_CATCHUP_PAGES,
) -> int:
    """Опросить один канал: лента + история при необходимости. Возвращает число новых постов."""
    stats = stats or TickStats()
    async with sessionmaker() as session:
        prev_max = await service.max_message_id(session, channel.id)

    started = utcnow()
    html = await client.fetch_channel_page(channel.username)
    page = parse_channel_page(html)
    stats.pages += 1
    report = await _save_page(sessionmaker, client, channel, page, utcnow())
    created = report.created
    stats.edited += report.edited

    # история: новый канал — несколько страниц назад; иначе — догоняем, пока не сомкнёмся с прошлым опросом
    budget = initial_pages if prev_max is None else max_catchup_pages
    oldest = page.min_message_id
    while budget > 0 and oldest is not None and oldest > 1:
        if prev_max is not None and oldest <= prev_max + 1:
            break
        hist_html = await client.fetch_channel_page(channel.username, before=oldest)
        hist = parse_channel_page(hist_html)
        stats.pages += 1
        budget -= 1
        if not hist.posts or hist.min_message_id is None or hist.min_message_id >= oldest:
            break
        hist_report = await _save_page(sessionmaker, client, channel, hist, utcnow())
        created += hist_report.created
        stats.edited += hist_report.edited
        oldest = hist.min_message_id

    async with sessionmaker() as session, session.begin():
        await service.mark_polled(session, channel.id, started, title=page.title, subscribers=page.subscribers)
    stats.created += created
    return created


async def run_rechecks(
    sessionmaker: async_sessionmaker[AsyncSession],
    client: TmeClient,
    *,
    limit: int = RECHECKS_PER_TICK,
    stats: TickStats | None = None,
) -> dict[str, int]:
    """Перепроверить посты, у которых наступила точка 1/24/48 ч (``?embed=1``)."""
    stats = stats or TickStats()
    async with sessionmaker() as session:
        due = await service.posts_due_for_recheck(session, utcnow(), limit=limit)
    for target in due:
        try:
            html = await client.fetch_embed(target.username, target.message_id)
            result = parse_embed(html)
            async with sessionmaker() as session, session.begin():
                outcome = await service.apply_embed_check(
                    session, target.post_id, result, utcnow(), image_loader=client.fetch_image
                )
            stats.rechecks[outcome] = stats.rechecks.get(outcome, 0) + 1
        except (StopRequested, TmeRateLimitedError):
            raise
        except EmbedParseError:
            stats.errors += 1
            log.warning("Нераспознанный ответ embed для поста %s — проверка отложена", target.post_id)
        except Exception:
            stats.errors += 1
            log.exception("Ошибка перепроверки поста %s", target.post_id)
    return stats.rechecks


async def run_gap_checks(
    sessionmaker: async_sessionmaker[AsyncSession],
    client: TmeClient,
    *,
    limit: int = GAP_CHECKS_PER_TICK,
    stats: TickStats | None = None,
) -> dict[str, int]:
    """Проверить пропуски в номерах ``a < k < b`` через embed ``k``."""
    stats = stats or TickStats()
    async with sessionmaker() as session:
        gaps = await service.find_gaps(session, limit=limit)
    for gap in gaps:
        try:
            html = await client.fetch_embed(gap.username, gap.message_id)
            result = parse_embed(html)
            async with sessionmaker() as session, session.begin():
                outcome = await service.resolve_gap(session, gap, result, utcnow(), image_loader=client.fetch_image)
            stats.gaps[outcome] = stats.gaps.get(outcome, 0) + 1
        except (StopRequested, TmeRateLimitedError):
            raise
        except EmbedParseError:
            stats.errors += 1
            log.warning("Нераспознанный ответ embed для пропуска %s/%s", gap.username, gap.message_id)
        except Exception:
            stats.errors += 1
            log.exception("Ошибка проверки пропуска %s/%s", gap.username, gap.message_id)
    return stats.gaps


async def poll_due_channels(
    sessionmaker: async_sessionmaker[AsyncSession],
    *,
    settings: Any,
    stop: asyncio.Event,
    client: TmeClient | None = None,
    stats: TickStats | None = None,
    channel_limit: int | None = None,
    initial_pages: int = INITIAL_HISTORY_PAGES,
    rechecks: bool = True,
    gaps: bool = True,
) -> int:
    """Один тик опроса. Возвращает число опрошенных каналов (контракт ``kuzatuv.workers.collector``)."""
    stats = stats if stats is not None else TickStats()
    own_client = client is None
    tme = client or TmeClient(max_rpm=settings.tme_max_rpm, stop=stop)
    polled = 0
    try:
        async with sessionmaker() as session:
            if not await service.is_source_enabled(session, "telegram"):
                return 0  # выключен в «Потоках»: к t.me не обращаемся совсем, в том числе за перепроверками
            due = await service.channels_due(
                session,
                utcnow(),
                hot_minutes=settings.poll_hot_minutes,
                cold_minutes=settings.poll_cold_minutes,
                limit=channel_limit,
            )
        for channel in due:
            if stop.is_set():
                break
            try:
                await poll_channel(sessionmaker, tme, channel, stats=stats, initial_pages=initial_pages)
            except (StopRequested, TmeRateLimitedError):
                raise
            except Exception:
                stats.errors += 1
                log.exception("Ошибка опроса канала %s", channel.username)
                # отмечаем попытку, чтобы не долбить сломанный канал каждый тик
                async with sessionmaker() as session, session.begin():
                    await service.mark_polled(session, channel.id, utcnow())
            polled += 1
            stats.channels += 1
        if rechecks and not stop.is_set():
            await run_rechecks(sessionmaker, tme, stats=stats)
        if gaps and not stop.is_set():
            await run_gap_checks(sessionmaker, tme, stats=stats)
    except StopRequested:
        log.info("Опрос прерван сигналом остановки")
    except TmeRateLimitedError:
        stats.errors += 1
        log.warning("t.me продолжает отвечать 429 — тик завершён досрочно")
    finally:
        if own_client:
            await tme.aclose()
    if stats.created or stats.edited or stats.rechecks or stats.gaps:
        log.info(
            "Тик: каналов %d, страниц %d, новых постов %d, правок %d, перепроверки %s, пропуски %s",
            stats.channels,
            stats.pages,
            stats.created,
            stats.edited,
            stats.rechecks,
            stats.gaps,
        )
    return polled
