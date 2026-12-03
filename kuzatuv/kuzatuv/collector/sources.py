"""Потоки: откуда система берёт рекламу. Выключатель источника действует на новые данные, собранное остаётся."""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from kuzatuv.core.db import utcnow

from .models import Channel, Post, SourceSwitch
from .schemas import SourceOut

TELEGRAM = "telegram"
SITES = "sites"
INSTAGRAM = "instagram"
OLX = "olx"
#: каждое объявление OLX — отдельный выключенный «канал» ``olx-<id>`` (см. ``olx.py``)
OLX_PREFIX = "olx-"

#: код → (название, что делает, подключён ли). Instagram вне MVP: читать его без входа в аккаунт нельзя (раздел 0 ТЗ).
CATALOG: dict[str, tuple[str, str, bool]] = {
    TELEGRAM: ("Telegram", "Посты и картинки из публичных каналов", True),
    SITES: ("Сайты", "Страницы, на которые ведёт реклама: переходы, счётчики и снимок экрана", True),
    OLX: ("OLX", "Объявления: похудение и «чудо-средства», лёгкий заработок, займы", True),
    INSTAGRAM: ("Instagram", "Пока не подключён: посты нельзя читать без входа в аккаунт", False),
}


async def is_source_enabled(session: AsyncSession, code: str) -> bool:
    """Источник включён, пока его не выключили. Не подключённый источник выключен всегда."""
    if code not in CATALOG or not CATALOG[code][2]:
        return False
    value = await session.scalar(select(SourceSwitch.enabled).where(SourceSwitch.code == code))
    return True if value is None else bool(value)


async def list_sources(session: AsyncSession) -> list[SourceOut]:
    rows = {r.code: r for r in (await session.execute(select(SourceSwitch))).scalars()}
    total, active, last = (
        await session.execute(
            select(func.count(), func.count().filter(Channel.enabled), func.max(Channel.last_polled_at)).where(
                Channel.username.not_like(f"{OLX_PREFIX}%")
            )
        )
    ).one()
    olx_last = await session.scalar(
        select(func.max(Channel.last_polled_at)).where(Channel.username.like(f"{OLX_PREFIX}%"))
    )
    day_ago = utcnow() - timedelta(days=1)
    recent = select(func.count()).select_from(Post).join(Channel, Channel.id == Post.channel_id)
    recent = recent.where(Post.first_seen_at >= day_ago)
    fresh = {
        TELEGRAM: await session.scalar(recent.where(Channel.username.not_like(f"{OLX_PREFIX}%"))),
        OLX: await session.scalar(recent.where(Channel.username.like(f"{OLX_PREFIX}%"))),
    }
    checked = {TELEGRAM: last, OLX: olx_last}
    out: list[SourceOut] = []
    for code, (title, description, available) in CATALOG.items():
        row = rows.get(code)
        is_tg = code == TELEGRAM
        out.append(
            SourceOut(
                code=code,
                title=title,
                description=description,
                available=available,
                enabled=available and (row is None or row.enabled),
                updated_at=row.updated_at if row else None,
                updated_by=row.updated_by if row else None,
                channels=int(total) if is_tg else None,
                channels_enabled=int(active) if is_tg else None,
                posts_last_day=int(fresh[code] or 0) if code in fresh else None,
                last_checked_at=checked.get(code),
            )
        )
    return out


async def set_source(session: AsyncSession, code: str, enabled: bool, by_user: str) -> SourceOut | None:
    """``None`` — неизвестный источник. ``ValueError`` — источник не подключён."""
    if code not in CATALOG:
        return None
    if not CATALOG[code][2]:
        raise ValueError(f"{CATALOG[code][0]} пока не подключён")
    now: datetime = utcnow()
    stmt = pg_insert(SourceSwitch).values(code=code, enabled=enabled, updated_at=now, updated_by=by_user)
    await session.execute(
        stmt.on_conflict_do_update(
            index_elements=[SourceSwitch.code],
            set_={"enabled": enabled, "updated_at": now, "updated_by": by_user},
        )
    )
    return next(s for s in await list_sources(session) if s.code == code)
