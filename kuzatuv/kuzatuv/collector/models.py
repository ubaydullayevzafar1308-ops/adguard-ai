"""Таблицы схемы ``collector`` (раздел 7.1 ТЗ). Пишет в них только модуль collector."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from kuzatuv.core.db import Base

PRIORITIES = ("hot", "cold")
SOURCES = ("seed", "olx", "discovered", "committee")
CHECK_RESULTS = ("ok", "edited", "deleted", "album")


class Channel(Base):
    __tablename__ = "channels"
    __table_args__ = (
        CheckConstraint("priority IN ('hot', 'cold')", name="priority"),
        CheckConstraint("source IN ('seed', 'olx', 'discovered', 'committee')", name="source"),
        {"schema": "collector"},
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    #: username без «@», в нижнем регистре (username Telegram регистронезависим)
    username: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    title: Mapped[str | None] = mapped_column(Text)
    subscribers: Mapped[int | None] = mapped_column(BigInteger)
    priority: Mapped[str] = mapped_column(Text, nullable=False, server_default="cold", default="cold")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"), default=True)
    source: Mapped[str] = mapped_column(Text, nullable=False, server_default="seed", default="seed")
    last_polled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class Post(Base):
    __tablename__ = "posts"
    __table_args__ = (
        UniqueConstraint("channel_id", "message_id"),
        Index("ix_posts_published_at", "published_at"),
        {"schema": "collector"},
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    channel_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("collector.channels.id", ondelete="CASCADE"), nullable=False
    )
    message_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    text_raw: Mapped[str | None] = mapped_column(Text)
    text_html_sha256: Mapped[str | None] = mapped_column(Text)
    text_sha256: Mapped[str | None] = mapped_column(Text)
    views: Mapped[int | None] = mapped_column(BigInteger)
    has_reklama_mark: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    links: Mapped[list[str]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"), default=list)
    mentions: Mapped[list[str]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"), default=list)
    media: Mapped[list[str]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"), default=list)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    deleted_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deleted_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    gap_after_min: Mapped[int | None] = mapped_column(Integer)
    # --- служебные поля (сверх ТЗ)
    #: id сообщений медиа-группы (альбома): в ленте t.me/s альбом показан одним постом, остальные id — не пропуски
    media_group_ids: Mapped[list[int]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb"), default=list
    )
    #: запись-заглушка для пропуска в номерах (поста не видели, embed ответил «Post not found»)
    is_stub: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)


class PostCheck(Base):
    __tablename__ = "post_checks"
    __table_args__ = (
        CheckConstraint("result IN ('ok', 'edited', 'deleted', 'album')", name="result"),
        Index("ix_post_checks_post_id", "post_id"),
        {"schema": "collector"},
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    post_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("collector.posts.id", ondelete="CASCADE"), nullable=False
    )
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    result: Mapped[str] = mapped_column(Text, nullable=False)


class SourceSwitch(Base):
    """Выключатель источника (``sources.py``). Нет строки — источник включён."""

    __tablename__ = "source_switches"
    __table_args__ = {"schema": "collector"}

    code: Mapped[str] = mapped_column(Text, primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_by: Mapped[str | None] = mapped_column(Text)
