"""Публичные функции модуля collector — единственный вход для соседей (раздел 7.1 ТЗ, CONVENTIONS §3).

Все функции с БД — ``async``, ``session`` первым аргументом, транзакцией владеет вызывающий (здесь только
``flush``). Возвращают Pydantic-DTO из ``schemas.py`` (реэкспортированы ниже), никогда ORM-объекты.

Что здесь есть:

* каналы: :func:`add_channel`, :func:`get_channel`, :func:`get_channel_by_username`, :func:`list_channels`,
  :func:`update_channel`, :func:`channel_exists`, :func:`channels_due`, :func:`mark_polled`, :func:`seed_channels`;
* посты: :func:`get_post`, :func:`get_posts`, :func:`list_posts`, :func:`post_permalink`, :func:`get_post_checks`;
* сбор: :func:`ingest_page_html` (разбор страницы ``t.me/s`` и сохранение постов — используется опросом,
  синтетикой и ``make demo``), :func:`ingest_page`, :func:`unknown_message_ids`;
* перепроверки (M10): :func:`posts_due_for_recheck`, :func:`apply_embed_check`, :func:`find_gaps`,
  :func:`resolve_gap`.

События (раздел 8): ``post.captured.v1`` (новый пост), ``post.edited.v1`` (сменился ``text_sha256``),
``post.deleted.v1`` (embed ответил «Post not found» или пропуск в номерах) — в той же транзакции, что и данные.
"""

from __future__ import annotations

import base64
import csv
import logging
import re
from collections import Counter
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from urllib.parse import unquote_to_bytes

from sqlalchemy import func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from kuzatuv.core.blob import get_blob_store
from kuzatuv.core.db import utcnow
from kuzatuv.core.events import POST_CAPTURED, POST_DELETED, POST_EDITED, publish
from kuzatuv.core.ports import BlobStore
from kuzatuv.core.security import mask_phones_in_text

from .models import PRIORITIES, SOURCES, Channel, Post, PostCheck
from .parser import (
    USERNAME_RE,
    ChannelPage,
    EmbedResult,
    ParsedPost,
    parse_channel_page,
    parse_embed,
    username_from_tme_url,
)
from .schemas import ChannelOut as ChannelOut
from .schemas import GapCandidate as GapCandidate
from .schemas import IngestReport as IngestReport
from .schemas import PostCheckOut as PostCheckOut
from .schemas import PostOut as PostOut
from .schemas import RecheckTarget as RecheckTarget
from .schemas import SeedReport as SeedReport
from .sources import OLX_PREFIX
from .sources import is_source_enabled as is_source_enabled

log = logging.getLogger(__name__)

ImageLoader = Callable[[str], Awaitable[bytes | None]]

#: Перепроверки через 1, 24 и 48 часов после публикации (раздел 7.1, п. 6).
RECHECK_OFFSETS: tuple[timedelta, ...] = (timedelta(hours=1), timedelta(hours=24), timedelta(hours=48))
#: Насколько старые посты ещё догоняем перепроверками (если воркер стоял).
RECHECK_HORIZON = timedelta(days=9)
#: Пропуск больше этого числа id подряд — это не удаление, а не загруженная история; embed не проверяем.
MAX_GAP_SPAN = 20
MAX_IMAGE_BYTES = 10 * 1024 * 1024
SEED_CSV = Path(__file__).resolve().parents[2] / "data" / "seeds" / "collector" / "channels.csv"


# --------------------------------------------------------------------------- username


def normalize_username(raw: str) -> str:
    """``@Daryo`` / ``https://t.me/s/daryo`` / ``t.me/daryo`` / ``daryo`` → ``daryo``. Иначе ``ValueError``."""
    value = (raw or "").strip()
    if not value:
        raise ValueError("Пустой username канала")
    if "/" in value or "." in value:
        name = username_from_tme_url(value)
        if name is None:
            raise ValueError(f"Не удалось извлечь username канала из ссылки: {value[:100]!r}")
        value = name
    value = value.lstrip("@")
    if not USERNAME_RE.match(value):
        raise ValueError(f"Некорректный username канала: {value[:100]!r} (латиница, цифры, «_», 5–32 символа)")
    return value.lower()


def _validate_choice(value: str, allowed: Sequence[str], what: str) -> str:
    if value not in allowed:
        raise ValueError(f"Недопустимое значение {what}: {value!r} (допустимо: {', '.join(allowed)})")
    return value


def _clean_title(title: str | None) -> str | None:
    if title is None:
        return None
    title = title.strip()[:500]
    return mask_phones_in_text(title) if title else None


# --------------------------------------------------------------------------- каналы


async def add_channel(
    session: AsyncSession,
    username: str,
    source: str = "seed",
    priority: str = "cold",
    title: str | None = None,
    subscribers: int | None = None,
    *,
    enabled: bool = True,
) -> tuple[ChannelOut, bool]:
    """Добавить канал (идемпотентно по username). Возвращает ``(канал, создан_ли)``; существующий не меняется."""
    name = normalize_username(username)
    _validate_choice(source, SOURCES, "source")
    _validate_choice(priority, PRIORITIES, "priority")
    stmt = (
        pg_insert(Channel)
        .values(
            username=name,
            source=source,
            priority=priority,
            title=_clean_title(title),
            subscribers=subscribers,
            enabled=enabled,
            created_at=utcnow(),
        )
        .on_conflict_do_nothing(index_elements=[Channel.username])
        .returning(Channel.id)
    )
    new_id = (await session.execute(stmt)).scalar_one_or_none()
    row = (await session.execute(select(Channel).where(Channel.username == name))).scalar_one()
    return ChannelOut.model_validate(row), new_id is not None


async def get_channel(session: AsyncSession, channel_id: int) -> ChannelOut | None:
    row = await session.get(Channel, channel_id)
    return ChannelOut.model_validate(row) if row is not None else None


async def get_channel_by_username(session: AsyncSession, username: str) -> ChannelOut | None:
    try:
        name = normalize_username(username)
    except ValueError:
        return None
    row = (await session.execute(select(Channel).where(Channel.username == name))).scalar_one_or_none()
    return ChannelOut.model_validate(row) if row is not None else None


async def channel_exists(session: AsyncSession, username: str) -> bool:
    """Есть ли канал в ``collector.channels`` (для smart_search/graph перед ``source.discovered.v1``)."""
    return await get_channel_by_username(session, username) is not None


async def list_channels(
    session: AsyncSession,
    *,
    enabled: bool | None = None,
    priority: str | None = None,
    source: str | None = None,
    q: str | None = None,
    limit: int | None = None,
    offset: int = 0,
) -> list[ChannelOut]:
    # объявления OLX — не каналы: в списке каналов их не показываем
    stmt = select(Channel).where(Channel.username.not_like(f"{OLX_PREFIX}%")).order_by(Channel.id)
    if enabled is not None:
        stmt = stmt.where(Channel.enabled.is_(enabled))
    if priority is not None:
        stmt = stmt.where(Channel.priority == _validate_choice(priority, PRIORITIES, "priority"))
    if source is not None:
        stmt = stmt.where(Channel.source == _validate_choice(source, SOURCES, "source"))
    if q:
        pattern = f"%{q.strip().lstrip('@').lower()}%"
        stmt = stmt.where(or_(Channel.username.like(pattern), func.lower(Channel.title).like(pattern)))
    if offset:
        stmt = stmt.offset(offset)
    if limit is not None:
        stmt = stmt.limit(limit)
    rows = (await session.execute(stmt)).scalars().all()
    return [ChannelOut.model_validate(r) for r in rows]


async def update_channel(session: AsyncSession, channel_id: int, changes: Mapping[str, Any]) -> ChannelOut | None:
    """Изменить поля канала (``title``, ``subscribers``, ``priority``, ``enabled``, ``source``)."""
    row = await session.get(Channel, channel_id)
    if row is None:
        return None
    allowed = {"title", "subscribers", "priority", "enabled", "source"}
    unknown = set(changes) - allowed
    if unknown:
        raise ValueError(f"Нельзя изменить поля канала: {', '.join(sorted(unknown))}")
    if "priority" in changes and changes["priority"] is not None:
        row.priority = _validate_choice(changes["priority"], PRIORITIES, "priority")
    if "source" in changes and changes["source"] is not None:
        row.source = _validate_choice(changes["source"], SOURCES, "source")
    if "enabled" in changes and changes["enabled"] is not None:
        row.enabled = bool(changes["enabled"])
    if "title" in changes:
        row.title = _clean_title(changes["title"])
    if "subscribers" in changes:
        value = changes["subscribers"]
        if value is not None and int(value) < 0:
            raise ValueError("Число подписчиков не может быть отрицательным")
        row.subscribers = value
    await session.flush()
    return ChannelOut.model_validate(row)


async def channels_due(
    session: AsyncSession,
    now: datetime | None = None,
    *,
    hot_minutes: int,
    cold_minutes: int,
    limit: int | None = None,
) -> list[ChannelOut]:
    """Каналы «к опросу»: включённые; ``hot`` — не опрашивались ``hot_minutes``, ``cold`` — ``cold_minutes``.

    Сначала никогда не опрошенные, затем ``hot``, затем самые давние.
    """
    now = now or utcnow()
    hot_cut = now - timedelta(minutes=hot_minutes)
    cold_cut = now - timedelta(minutes=cold_minutes)
    stmt = (
        select(Channel)
        .where(Channel.enabled.is_(True))
        .where(
            or_(
                Channel.last_polled_at.is_(None),
                (Channel.priority == "hot") & (Channel.last_polled_at <= hot_cut),
                (Channel.priority == "cold") & (Channel.last_polled_at <= cold_cut),
            )
        )
        .order_by(
            Channel.last_polled_at.is_(None).desc(),
            (Channel.priority == "hot").desc(),
            Channel.last_polled_at.asc().nulls_first(),
            Channel.id,
        )
    )
    if limit is not None:
        stmt = stmt.limit(limit)
    rows = (await session.execute(stmt)).scalars().all()
    return [ChannelOut.model_validate(r) for r in rows]


async def mark_polled(
    session: AsyncSession,
    channel_id: int,
    at: datetime | None = None,
    *,
    title: str | None = None,
    subscribers: int | None = None,
) -> None:
    """Отметить опрос канала (``last_polled_at``) и обновить название/подписчиков, если страница их показала."""
    values: dict[str, Any] = {"last_polled_at": at or utcnow()}
    if title:
        values["title"] = _clean_title(title)
    if subscribers is not None:
        values["subscribers"] = subscribers
    await session.execute(update(Channel).where(Channel.id == channel_id).values(**values))


async def seed_channels(session: AsyncSession, path: str | Path | None = None) -> SeedReport:
    """Загрузить каналы из CSV (``username,title[,priority]``) с ``source='seed'``; идемпотентно."""
    csv_path = Path(path) if path else SEED_CSV
    created = skipped = total = 0
    rejected: list[str] = []
    with csv_path.open(encoding="utf-8", newline="") as fh:
        for line_no, row in enumerate(csv.DictReader(fh), start=2):
            raw = (row.get("username") or "").strip()
            if not raw or raw.startswith("#"):
                continue
            total += 1
            priority = (row.get("priority") or "cold").strip() or "cold"
            try:
                _, was_created = await add_channel(
                    session, raw, source="seed", priority=priority, title=(row.get("title") or None)
                )
            except ValueError as exc:
                rejected.append(f"строка {line_no}: {exc}")
                continue
            if was_created:
                created += 1
            else:
                skipped += 1
    return SeedReport(total=total, created=created, skipped=skipped, rejected=rejected)


# --------------------------------------------------------------------------- посты: чтение


def _permalink(username: str, message_id: int, links: Sequence[str] | None = None) -> str:
    if username.startswith(OLX_PREFIX):  # у объявления первая ссылка — оно само
        return links[0] if links else "https://www.olx.uz/"
    return f"https://t.me/{username}/{message_id}"


def _post_out(post: Post, username: str) -> PostOut:
    return PostOut(
        id=post.id,
        channel_id=post.channel_id,
        username=username,
        message_id=post.message_id,
        permalink=_permalink(username, post.message_id, post.links),
        published_at=post.published_at,
        edited_at=post.edited_at,
        text_raw=post.text_raw,
        text_html_sha256=post.text_html_sha256,
        text_sha256=post.text_sha256,
        views=post.views,
        has_reklama_mark=post.has_reklama_mark,
        links=list(post.links or []),
        mentions=list(post.mentions or []),
        media=list(post.media or []),
        media_group_ids=list(post.media_group_ids or []),
        first_seen_at=post.first_seen_at,
        last_seen_at=post.last_seen_at,
        deleted_from=post.deleted_from,
        deleted_to=post.deleted_to,
        gap_after_min=post.gap_after_min,
        is_stub=post.is_stub,
    )


async def get_post(session: AsyncSession, post_id: int) -> PostOut | None:
    """Пост по id: канал, текст, media (sha256), links, mentions, интервал удаления и т.д."""
    row = (
        await session.execute(
            select(Post, Channel.username).join(Channel, Channel.id == Post.channel_id).where(Post.id == post_id)
        )
    ).first()
    return _post_out(row[0], row[1]) if row is not None else None


async def get_posts(session: AsyncSession, ids: Iterable[int]) -> list[PostOut]:
    """Посты по списку id (в порядке ``ids``; ненайденные пропускаются)."""
    wanted = [int(i) for i in ids]
    if not wanted:
        return []
    rows = (
        await session.execute(
            select(Post, Channel.username).join(Channel, Channel.id == Post.channel_id).where(Post.id.in_(wanted))
        )
    ).all()
    by_id = {p.id: _post_out(p, u) for p, u in rows}
    return [by_id[i] for i in wanted if i in by_id]


async def list_posts(
    session: AsyncSession,
    *,
    channel: str | int | None = None,
    since: datetime | None = None,
    include_stubs: bool = True,
    limit: int = 100,
    offset: int = 0,
) -> list[PostOut]:
    """Посты канала (username или id) с момента ``since`` (по времени публикации; у заглушек — по ``deleted_to``).

    Сортировка — сначала новые. Неизвестный канал → пустой список.
    """
    stmt = select(Post, Channel.username).join(Channel, Channel.id == Post.channel_id)
    if channel is not None and channel != "":
        if isinstance(channel, int) or str(channel).isdigit():
            stmt = stmt.where(Channel.id == int(channel))
        else:
            try:
                stmt = stmt.where(Channel.username == normalize_username(str(channel)))
            except ValueError:
                return []
    moment = func.coalesce(Post.published_at, Post.deleted_to, Post.first_seen_at)
    if since is not None:
        stmt = stmt.where(moment >= since)
    if not include_stubs:
        stmt = stmt.where(Post.is_stub.is_(False))
    stmt = stmt.order_by(moment.desc(), Post.id.desc()).offset(offset).limit(limit)
    rows = (await session.execute(stmt)).all()
    return [_post_out(p, u) for p, u in rows]


async def post_permalink(session: AsyncSession, post_id: int) -> str | None:
    """Публичная ссылка на пост: ``https://t.me/<username>/<message_id>``."""
    row = (
        await session.execute(
            select(Channel.username, Post.message_id, Post.links)
            .join(Post, Post.channel_id == Channel.id)
            .where(Post.id == post_id)
        )
    ).first()
    return _permalink(row[0], row[1], row[2]) if row is not None else None


async def get_post_checks(session: AsyncSession, post_id: int) -> list[PostCheckOut]:
    rows = (
        await session.execute(select(PostCheck).where(PostCheck.post_id == post_id).order_by(PostCheck.checked_at))
    ).scalars()
    return [PostCheckOut.model_validate(r) for r in rows]


async def count_posts(session: AsyncSession, *, include_stubs: bool = False) -> int:
    stmt = select(func.count()).select_from(Post)
    if not include_stubs:
        stmt = stmt.where(Post.is_stub.is_(False))
    return int((await session.execute(stmt)).scalar_one())


# --------------------------------------------------------------------------- картинки


_DATA_URL_RE = re.compile(r"^data:([\w/+.-]*)(;base64)?,(.*)$", re.S | re.I)


def _sniff_content_type(data: bytes) -> str:
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return "application/octet-stream"


def decode_data_url(url: str) -> bytes | None:
    """``data:image/png;base64,...`` → байты (синтетика кладёт картинки прямо в HTML)."""
    m = _DATA_URL_RE.match(url.strip())
    if not m:
        return None
    try:
        payload = base64.b64decode(m.group(3), validate=False) if m.group(2) else unquote_to_bytes(m.group(3))
    except (ValueError, TypeError):
        return None
    return payload or None


async def _store_images(
    post: ParsedPost,
    store: BlobStore,
    images: Mapping[str, bytes] | None,
    image_loader: ImageLoader | None,
    report: IngestReport | None,
) -> list[str]:
    """Сохранить картинки поста в BlobStore сразу при сборе; вернуть список sha256 (порядок как в посте)."""
    shas: list[str] = []
    for url in post.image_urls:
        data: bytes | None = None
        try:
            if url.startswith("data:"):
                data = decode_data_url(url)
            elif images is not None and url in images:
                data = images[url]
            elif image_loader is not None:
                data = await image_loader(url)
        except Exception:  # сеть/хранилище: пост сохраняем без этой картинки
            log.warning("Не удалось скачать картинку поста %s/%s", post.username, post.message_id, exc_info=True)
            data = None
        if not data or len(data) > MAX_IMAGE_BYTES:
            if report is not None and (image_loader is not None or images is not None or url.startswith("data:")):
                report.images_failed += 1
            continue
        sha = await store.put(bytes(data), _sniff_content_type(bytes(data)))
        if sha not in shas:
            shas.append(sha)
        if report is not None:
            report.images_saved += 1
    return shas


def _mask_links(links: Iterable[str]) -> list[str]:
    """Телефон в открытом виде допустим только в сыром тексте поста — в ``links`` (tel:, wa.me) маскируем."""
    return [mask_phones_in_text(link) for link in links]


# --------------------------------------------------------------------------- сбор: запись постов


def _event_data(post: Post, username: str, **extra: Any) -> dict[str, Any]:
    return {
        "post_id": post.id,
        "channel_id": post.channel_id,
        "username": username,
        "message_id": post.message_id,
        **extra,
    }


def _subject(username: str, message_id: int) -> str:
    return f"post/{username}/{message_id}"


async def _apply_edit(
    session: AsyncSession,
    row: Post,
    parsed: ParsedPost,
    username: str,
    at: datetime,
    store: BlobStore,
    images: Mapping[str, bytes] | None,
    image_loader: ImageLoader | None,
    report: IngestReport | None,
) -> None:
    """Текст поста изменился: сохранить новую версию HTML (доказательство) и опубликовать ``post.edited.v1``."""
    old_sha = row.text_sha256
    row.text_html_sha256 = await store.put(parsed.html_bytes, "text/html; charset=utf-8")
    row.text_raw = parsed.text_raw
    row.text_sha256 = parsed.text_sha256
    row.has_reklama_mark = parsed.has_reklama_mark
    row.links = _mask_links(parsed.links)
    row.mentions = list(parsed.mentions)
    new_media = await _store_images(parsed, store, images, image_loader, report)
    if new_media:
        row.media = list(dict.fromkeys([*(row.media or []), *new_media]))
    row.edited_at = at
    await session.flush()
    await publish(
        session,
        POST_EDITED,
        _subject(username, row.message_id),
        _event_data(row, username, old_text_sha256=old_sha, text_sha256=row.text_sha256, edited_at=at),
    )


async def _upsert_posts(
    session: AsyncSession,
    channel: Channel,
    posts: Sequence[ParsedPost],
    fetched_at: datetime,
    *,
    store: BlobStore,
    images: Mapping[str, bytes] | None,
    image_loader: ImageLoader | None,
    report: IngestReport,
) -> None:
    username = channel.username
    ids = [p.message_id for p in posts]
    existing: dict[int, Post] = {}
    if ids:
        rows = (
            await session.execute(select(Post).where(Post.channel_id == channel.id, Post.message_id.in_(ids)))
        ).scalars()
        existing = {r.message_id: r for r in rows}

    for parsed in posts:
        report.parsed += 1
        row = existing.get(parsed.message_id)
        if row is None:
            html_sha = await store.put(parsed.html_bytes, "text/html; charset=utf-8")
            media = await _store_images(parsed, store, images, image_loader, report)
            stmt = (
                pg_insert(Post)
                .values(
                    channel_id=channel.id,
                    message_id=parsed.message_id,
                    published_at=parsed.published_at,
                    text_raw=parsed.text_raw,
                    text_html_sha256=html_sha,
                    text_sha256=parsed.text_sha256,
                    views=parsed.views,
                    has_reklama_mark=parsed.has_reklama_mark,
                    links=_mask_links(parsed.links),
                    mentions=list(parsed.mentions),
                    media=media,
                    media_group_ids=list(parsed.media_group_ids),
                    first_seen_at=fetched_at,
                    last_seen_at=fetched_at,
                )
                .on_conflict_do_nothing(index_elements=[Post.channel_id, Post.message_id])
                .returning(Post.id)
            )
            new_id = (await session.execute(stmt)).scalar_one_or_none()
            if new_id is None:  # параллельная вставка того же поста — дубля нет, события тоже
                report.unchanged += 1
                continue
            post = await session.get(Post, new_id)
            assert post is not None
            await publish(
                session,
                POST_CAPTURED,
                _subject(username, parsed.message_id),
                _event_data(
                    post,
                    username,
                    published_at=parsed.published_at,
                    text_sha256=parsed.text_sha256,
                    has_reklama_mark=parsed.has_reklama_mark,
                ),
            )
            report.created += 1
            report.post_ids.append(new_id)
            report.created_ids.append(new_id)
            continue

        # уже видели: обновляем просмотры/last_seen, проверяем правку текста
        report.post_ids.append(row.id)
        row.last_seen_at = max(row.last_seen_at, fetched_at) if row.last_seen_at else fetched_at
        if parsed.views is not None:
            row.views = parsed.views
        if row.published_at is None and parsed.published_at is not None:
            row.published_at = parsed.published_at
        if parsed.media_group_ids:
            row.media_group_ids = sorted({*(row.media_group_ids or []), *parsed.media_group_ids})
        if row.is_stub:
            # заглушка пропуска, а пост нашёлся: заполняем как новый и публикуем post.captured.v1
            row.is_stub = False
            row.deleted_from = row.deleted_to = None
            row.text_raw = parsed.text_raw
            row.text_sha256 = parsed.text_sha256
            row.text_html_sha256 = await store.put(parsed.html_bytes, "text/html; charset=utf-8")
            row.has_reklama_mark = parsed.has_reklama_mark
            row.links = _mask_links(parsed.links)
            row.mentions = list(parsed.mentions)
            row.media = await _store_images(parsed, store, images, image_loader, report)
            await session.flush()
            await publish(
                session,
                POST_CAPTURED,
                _subject(username, row.message_id),
                _event_data(row, username, published_at=row.published_at, text_sha256=row.text_sha256),
            )
            report.created += 1
            report.created_ids.append(row.id)
        elif row.text_sha256 != parsed.text_sha256:
            await _apply_edit(session, row, parsed, username, fetched_at, store, images, image_loader, report)
            report.edited += 1
        else:
            report.unchanged += 1
    await session.flush()


async def recompute_gap_after(session: AsyncSession, channel_id: int) -> None:
    """``gap_after_min`` = минуты до следующего поста канала (по message_id; заглушки не учитываются)."""
    await session.execute(
        text(
            """
            UPDATE collector.posts AS p SET gap_after_min = sub.gap
            FROM (
                SELECT id,
                       floor(extract(epoch FROM (lead(published_at) OVER w - published_at)) / 60)::int AS gap
                FROM collector.posts
                WHERE channel_id = :cid AND NOT is_stub AND published_at IS NOT NULL
                WINDOW w AS (ORDER BY message_id)
            ) AS sub
            WHERE p.id = sub.id AND p.gap_after_min IS DISTINCT FROM sub.gap
            """
        ),
        {"cid": channel_id},
    )


async def _get_or_create_channel_row(
    session: AsyncSession, username: str, *, source: str, priority: str, title: str | None, subscribers: int | None
) -> Channel:
    out, _ = await add_channel(
        session, username, source=source, priority=priority, title=title, subscribers=subscribers
    )
    row = await session.get(Channel, out.id)
    assert row is not None
    return row


def _channel_posts(username: str, page: ChannelPage) -> list[ParsedPost]:
    """Посты страницы, принадлежащие каналу.

    У канала может быть несколько username (основной + дополнительные): ``t.me/s/mashina_bozori`` отдаёт посты
    с ``data-post="moshinabozor/…"``. Поэтому принимаем посты под нашим username и под основным username
    страницы (самым частым в ``data-post``); посты с иными username (чужая разметка) — пропускаем.
    """
    names = Counter(p.username.lower() for p in page.posts)
    if not names:
        return []
    accepted = {username, names.most_common(1)[0][0]}
    if page.username:
        accepted.add(page.username.lower())
    posts = [p for p in page.posts if p.username.lower() in accepted]
    if len(posts) != len(page.posts):
        log.warning("На странице %s есть посты других каналов — пропущены", username)
    if username not in names:
        log.info("Канал %s публикует под основным username %s", username, names.most_common(1)[0][0])
    return posts


async def ingest_page(
    session: AsyncSession,
    username: str,
    page: ChannelPage,
    fetched_at: datetime | None = None,
    *,
    images: Mapping[str, bytes] | None = None,
    image_loader: ImageLoader | None = None,
    blob_store: BlobStore | None = None,
    source: str = "seed",
    priority: str = "cold",
) -> IngestReport:
    """Сохранить уже разобранную страницу канала (канал создаётся, если его нет)."""
    fetched_at = fetched_at or utcnow()
    store = blob_store or get_blob_store()
    channel = await _get_or_create_channel_row(
        session, username, source=source, priority=priority, title=page.title, subscribers=page.subscribers
    )
    posts = _channel_posts(channel.username, page)
    report = IngestReport(
        channel_id=channel.id,
        username=channel.username,
        min_message_id=min((p.message_id for p in posts), default=None),
        max_message_id=max((p.message_id for p in posts), default=None),
    )
    await _upsert_posts(
        session, channel, posts, fetched_at, store=store, images=images, image_loader=image_loader, report=report
    )
    if page.title and not channel.title:
        channel.title = _clean_title(page.title)
    if page.subscribers is not None:
        channel.subscribers = page.subscribers
    await recompute_gap_after(session, channel.id)
    await session.flush()
    return report


async def ingest_page_html(
    session: AsyncSession,
    username: str,
    html: str,
    fetched_at: datetime | None = None,
    *,
    images: Mapping[str, bytes] | None = None,
    image_loader: ImageLoader | None = None,
    blob_store: BlobStore | None = None,
    source: str = "seed",
    priority: str = "cold",
) -> IngestReport:
    """Разобрать HTML страницы ``t.me/s/<username>`` и сохранить посты (тот же путь, что у опроса).

    * новый пост: сырой HTML и картинки → BlobStore (SHA-256), строка ``posts``, ``post.captured.v1``;
    * уже известный: ``views``/``last_seen_at``; сменился ``text_sha256`` → ``post.edited.v1``;
    * повторная загрузка той же страницы дублей не создаёт.

    Картинки: ``data:``-URL декодируются из HTML; иначе ищутся в ``images`` (url → bytes) или скачиваются
    ``image_loader``; без источника пост сохраняется без них. Синтетика и ``make demo`` вызывают эту функцию
    без сети.
    """
    page = parse_channel_page(html)
    return await ingest_page(
        session,
        username,
        page,
        fetched_at,
        images=images,
        image_loader=image_loader,
        blob_store=blob_store,
        source=source,
        priority=priority,
    )


async def unknown_message_ids(session: AsyncSession, channel_id: int, ids: Iterable[int]) -> set[int]:
    """Какие из ``ids`` ещё не сохранены (чтобы скачивать картинки только новых постов)."""
    wanted = {int(i) for i in ids}
    if not wanted:
        return set()
    known = (
        await session.execute(select(Post.message_id).where(Post.channel_id == channel_id, Post.message_id.in_(wanted)))
    ).scalars()
    return wanted - set(known)


async def max_message_id(session: AsyncSession, channel_id: int) -> int | None:
    return (
        await session.execute(
            select(func.max(Post.message_id)).where(Post.channel_id == channel_id, Post.is_stub.is_(False))
        )
    ).scalar_one_or_none()


# --------------------------------------------------------------------------- перепроверки (M10)


async def posts_due_for_recheck(
    session: AsyncSession,
    now: datetime | None = None,
    *,
    limit: int = 50,
    offsets: Sequence[timedelta] = RECHECK_OFFSETS,
) -> list[RecheckTarget]:
    """Посты, у которых наступила контрольная точка перепроверки (1/24/48 ч после публикации).

    Точка ``published_at + offset`` «наступила», если она ``<= now`` и позже последней проверки поста
    (или ``first_seen_at``, если проверок не было). Удалённые посты и заглушки не перепроверяются.
    """
    now = now or utcnow()
    offset_secs = [int(o.total_seconds()) for o in offsets]
    rows = (
        await session.execute(
            text(
                """
                SELECT p.id, p.channel_id, c.username, p.message_id
                FROM collector.posts AS p
                JOIN collector.channels AS c ON c.id = p.channel_id
                LEFT JOIN LATERAL (
                    SELECT max(pc.checked_at) AS last_check FROM collector.post_checks AS pc WHERE pc.post_id = p.id
                ) AS lc ON true
                WHERE NOT p.is_stub
                  AND p.deleted_to IS NULL
                  AND p.published_at IS NOT NULL
                  AND p.published_at > :horizon
                  AND c.enabled
                  AND EXISTS (
                      SELECT 1 FROM unnest(CAST(:offsets AS int[])) AS o(sec)
                      WHERE p.published_at + make_interval(secs => o.sec) <= :now
                        AND p.published_at + make_interval(secs => o.sec) > coalesce(lc.last_check, p.first_seen_at)
                  )
                ORDER BY p.published_at, p.id
                LIMIT :limit
                """
            ),
            {"now": now, "horizon": now - RECHECK_HORIZON, "offsets": offset_secs, "limit": limit},
        )
    ).all()
    return [RecheckTarget(post_id=r[0], channel_id=r[1], username=r[2], message_id=r[3]) for r in rows]


def _as_embed(result_or_html: EmbedResult | str) -> EmbedResult:
    return result_or_html if isinstance(result_or_html, EmbedResult) else parse_embed(result_or_html)


async def _last_successful_check(session: AsyncSession, post: Post) -> datetime:
    last = (
        await session.execute(
            select(func.max(PostCheck.checked_at)).where(
                PostCheck.post_id == post.id, PostCheck.result.in_(("ok", "edited", "album"))
            )
        )
    ).scalar_one_or_none()
    candidates = [d for d in (last, post.last_seen_at) if d is not None]
    return max(candidates) if candidates else post.first_seen_at


async def apply_embed_check(
    session: AsyncSession,
    post_id: int,
    embed: EmbedResult | str,
    checked_at: datetime | None = None,
    *,
    images: Mapping[str, bytes] | None = None,
    image_loader: ImageLoader | None = None,
    blob_store: BlobStore | None = None,
) -> Literal["ok", "edited", "deleted", "album"]:
    """Записать результат перепроверки ``?embed=1`` (строка ``post_checks``).

    * «Post not found» → ``deleted``: ``deleted_from`` = последняя успешная проверка (или ``last_seen_at``),
      ``deleted_to`` = время текущей проверки; событие ``post.deleted.v1``;
    * текст изменился → ``edited`` + ``post.edited.v1``;
    * в ответе медиа-группа → ``album`` (не удаление);
    * иначе ``ok``.

    Нераспознанный ответ → ``EmbedParseError`` (из ``parse_embed``), ничего не пишется.
    """
    result = _as_embed(embed)
    checked_at = checked_at or utcnow()
    row = (
        await session.execute(
            select(Post, Channel.username).join(Channel, Channel.id == Post.channel_id).where(Post.id == post_id)
        )
    ).first()
    if row is None:
        raise ValueError(f"Пост {post_id} не найден")
    post, username = row
    outcome: Literal["ok", "edited", "deleted", "album"]

    if result.status == "not_found":
        if post.deleted_to is None:
            post.deleted_from = await _last_successful_check(session, post)
            post.deleted_to = checked_at
            await session.flush()
            await publish(
                session,
                POST_DELETED,
                _subject(username, post.message_id),
                _event_data(post, username, deleted_from=post.deleted_from, deleted_to=post.deleted_to, stub=False),
            )
        outcome = "deleted"
    else:
        parsed = result.post
        assert parsed is not None
        post.last_seen_at = max(post.last_seen_at, checked_at)
        if parsed.views is not None:
            post.views = parsed.views
        if result.media_group_ids:
            post.media_group_ids = sorted({*(post.media_group_ids or []), *result.media_group_ids})
        if post.text_sha256 is not None and parsed.text_sha256 != post.text_sha256:
            store = blob_store or get_blob_store()
            await _apply_edit(session, post, parsed, username, checked_at, store, images, image_loader, None)
            outcome = "edited"
        else:
            outcome = "album" if result.status == "album" else "ok"
    session.add(PostCheck(post_id=post.id, checked_at=checked_at, result=outcome))
    await session.flush()
    return outcome


async def find_gaps(
    session: AsyncSession,
    channel_id: int | None = None,
    *,
    limit: int = 50,
    max_span: int = MAX_GAP_SPAN,
) -> list[GapCandidate]:
    """Пропуски в номерах: соседние сохранённые посты ``a < k < b`` без поста ``k``.

    Номера, закрытые альбомом (``media_group_ids``) или заглушкой, пропуском не считаются. Дыра шире
    ``max_span`` id — это не загруженная история, а не удаления: её не проверяем.
    """
    stmt = (
        select(
            Post.channel_id, Channel.username, Post.message_id, Post.published_at, Post.media_group_ids, Post.is_stub
        )
        .join(Channel, Channel.id == Post.channel_id)
        .where(Channel.enabled.is_(True))
        .order_by(Post.channel_id, Post.message_id)
    )
    if channel_id is not None:
        stmt = stmt.where(Post.channel_id == channel_id)
    rows = (await session.execute(stmt)).all()

    by_channel: dict[int, list[Any]] = {}
    for r in rows:
        by_channel.setdefault(r.channel_id, []).append(r)

    out: list[GapCandidate] = []
    for cid, items in by_channel.items():
        covered: set[int] = set()
        for r in items:
            covered.add(r.message_id)
            covered.update(int(x) for x in (r.media_group_ids or []))
        real = [r for r in items if not r.is_stub]
        for a, b in zip(real, real[1:], strict=False):
            span = b.message_id - a.message_id - 1
            if span <= 0 or span > max_span:
                continue
            for k in range(a.message_id + 1, b.message_id):
                if k in covered:
                    continue
                out.append(
                    GapCandidate(
                        channel_id=cid,
                        username=a.username,
                        message_id=k,
                        prev_message_id=a.message_id,
                        next_message_id=b.message_id,
                        prev_published_at=a.published_at,
                        next_published_at=b.published_at,
                    )
                )
                if len(out) >= limit:
                    return out
    return out


async def resolve_gap(
    session: AsyncSession,
    gap: GapCandidate,
    embed: EmbedResult | str,
    checked_at: datetime | None = None,
    *,
    images: Mapping[str, bytes] | None = None,
    image_loader: ImageLoader | None = None,
    blob_store: BlobStore | None = None,
) -> Literal["found", "album", "deleted"]:
    """Итог embed-проверки пропуска ``k``.

    * «Post not found» → запись-заглушка ``posts`` (``is_stub``) с ``deleted_from = published_at(a)``,
      ``deleted_to = published_at(b)``, строка ``post_checks`` (``deleted``) и ``post.deleted.v1``;
    * медиа-группа → номер входит в альбом: id добавляются в ``media_group_ids`` поста-альбома (если его нет —
      пост сохраняется из ответа embed);
    * пост найден → сохраняется как обычный новый пост (``post.captured.v1``).
    """
    result = _as_embed(embed)
    checked_at = checked_at or utcnow()
    channel = await session.get(Channel, gap.channel_id)
    if channel is None:
        raise ValueError(f"Канал {gap.channel_id} не найден")
    store = blob_store or get_blob_store()

    if result.status == "not_found":
        stmt = (
            pg_insert(Post)
            .values(
                channel_id=channel.id,
                message_id=gap.message_id,
                is_stub=True,
                deleted_from=gap.prev_published_at,
                deleted_to=gap.next_published_at,
                first_seen_at=checked_at,
                last_seen_at=checked_at,
                links=[],
                mentions=[],
                media=[],
                media_group_ids=[],
            )
            .on_conflict_do_nothing(index_elements=[Post.channel_id, Post.message_id])
            .returning(Post.id)
        )
        new_id = (await session.execute(stmt)).scalar_one_or_none()
        if new_id is not None:
            stub = await session.get(Post, new_id)
            assert stub is not None
            session.add(PostCheck(post_id=new_id, checked_at=checked_at, result="deleted"))
            await session.flush()
            await publish(
                session,
                POST_DELETED,
                _subject(channel.username, gap.message_id),
                _event_data(
                    stub, channel.username, deleted_from=stub.deleted_from, deleted_to=stub.deleted_to, stub=True
                ),
            )
        return "deleted"

    parsed = result.post
    assert parsed is not None
    if result.status == "album":
        group = sorted({*result.media_group_ids, gap.message_id})
        owner = (
            await session.execute(
                select(Post)
                .where(Post.channel_id == channel.id, Post.message_id.in_(group), Post.is_stub.is_(False))
                .order_by(Post.message_id)
                .limit(1)
            )
        ).scalar_one_or_none()
        if owner is not None:
            owner.media_group_ids = sorted({*(owner.media_group_ids or []), *group})
            session.add(PostCheck(post_id=owner.id, checked_at=checked_at, result="album"))
            await session.flush()
            return "album"
        parsed.media_group_ids = group

    report = IngestReport(channel_id=channel.id, username=channel.username)
    await _upsert_posts(
        session,
        channel,
        [parsed],
        checked_at,
        store=store,
        images=images,
        image_loader=image_loader,
        report=report,
    )
    await recompute_gap_after(session, channel.id)
    return "album" if result.status == "album" else "found"
