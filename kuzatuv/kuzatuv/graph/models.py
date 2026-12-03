"""Таблицы схемы ``graph`` (раздел 7.5 ТЗ). Пишет в них только модуль graph.

* ``nodes`` — узлы графа улик. Типы — ровно 9 из 7.5 (узлов «человек» нет, раздел 2): ``channel``, ``domain``,
  ``tracker``, ``promo``, ``bot``, ``phone_hash`` (значение — только ``hash_phone()``), ``creative_group``,
  ``text_print``, ``legal_entity``. ``label`` — подпись для экрана (для ``phone_hash`` — маска телефона).
* ``edges`` — рёбра ``channel —evidence→ entity`` (и ``domain —tracker→ tracker``, ``domain —redirect→ domain``):
  тип улики, вес из таблицы 7.5, пост-источник. Уникальность ``(src, dst, evidence, post_id)`` — повторная
  обработка поста не дублирует рёбра.
* ``clusters`` / ``cluster_members`` — сети (уверенность noisy-OR, роли, гипотезы, версия алгоритма).
* ``requests`` — черновики официальных запросов по ``destination`` без владельца.
* ``domains`` — статусы доменов (``new``/``mirror``/``requested``/``blocked``/``blocked_but_active``), трекеры,
  цепочка редиректов, скриншот лендинга (sha256 в BlobStore), время проверки.
* ``link_resolutions`` — кэш разрешения ссылок (цепочка редиректов, трекеры), чтобы один и тот же URL не
  открывался заново на каждом посте волны.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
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

SCHEMA = "graph"

NODE_TYPES = (
    "channel",
    "domain",
    "tracker",
    "promo",
    "bot",
    "phone_hash",
    "creative_group",
    "text_print",
    "legal_entity",
)
DOMAIN_STATUSES = ("new", "mirror", "requested", "blocked", "blocked_but_active")
ADDRESSEES = ("telegram", "registrar", "hosting", "payment")
REQUEST_STATUSES = ("draft", "sent", "answered", "cancelled")
MEMBER_ROLES = ("publisher", "destination", "intermediary", "creative_origin", "evidence")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class Node(Base):
    __tablename__ = "nodes"
    __table_args__ = (
        UniqueConstraint("type", "value"),
        CheckConstraint(_in("type", NODE_TYPES), name="type"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    type: Mapped[str] = mapped_column(Text, nullable=False)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    #: подпись для экрана; для phone_hash — маска ``+998 90 ***-**-12`` (не телефон в открытом виде)
    label: Mapped[str | None] = mapped_column(Text)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class Edge(Base):
    __tablename__ = "edges"
    __table_args__ = (
        UniqueConstraint("src_node", "dst_node", "evidence", "post_id", postgresql_nulls_not_distinct=True),
        Index("ix_edges_dst_node", "dst_node"),
        Index("ix_edges_post_id", "post_id"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    src_node: Mapped[int] = mapped_column(
        BigInteger, ForeignKey(f"{SCHEMA}.nodes.id", ondelete="CASCADE"), nullable=False
    )
    dst_node: Mapped[int] = mapped_column(
        BigInteger, ForeignKey(f"{SCHEMA}.nodes.id", ondelete="CASCADE"), nullable=False
    )
    #: тип улики: domain / tracker / promo / bot / phone / text / creative / redirect / mention / owner
    evidence: Mapped[str] = mapped_column(Text, nullable=False)
    weight: Mapped[float] = mapped_column(Float, nullable=False)
    #: collector.posts.id (голый id, без FK между схемами); NULL — улика не из поста (лендинг, редирект)
    post_id: Mapped[int | None] = mapped_column(BigInteger)
    #: время публикации поста-источника (для волн и «чей креатив раньше»)
    seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: подробности: {"kind": "href"|"hop"|"final", "url": ...} (телефоны в url замаскированы)
    detail: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class Cluster(Base):
    __tablename__ = "clusters"
    __table_args__ = ({"schema": SCHEMA},)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    confidence: Mapped[float] = mapped_column(Float, nullable=False, server_default="0", default=0.0)
    #: {"<type>:<value>": ["publisher", ...]} — роли узлов
    roles: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    #: {"operator": p, "intermediary": p, "coincidence": p}, сумма = 1
    hypotheses: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    algo_version: Mapped[str] = mapped_column(Text, nullable=False)
    #: первоисточник: destination с максимальным PageRank
    origin_node_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey(f"{SCHEMA}.nodes.id", ondelete="SET NULL")
    )
    #: пары каналов с уверенностью, признаки гипотез, улики — для карточки «Профиль сети»
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    #: отпечаток состава/уверенности: cluster.updated.v1 публикуется только при изменении (нет зацикливания)
    fingerprint: Mapped[str | None] = mapped_column(Text)
    has_red: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class ClusterMember(Base):
    __tablename__ = "cluster_members"
    __table_args__ = (
        CheckConstraint(_in("role", MEMBER_ROLES), name="role"),
        Index("ix_cluster_members_node_id", "node_id"),
        {"schema": SCHEMA},
    )

    cluster_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey(f"{SCHEMA}.clusters.id", ondelete="CASCADE"), primary_key=True
    )
    node_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey(f"{SCHEMA}.nodes.id", ondelete="CASCADE"), primary_key=True
    )
    role: Mapped[str] = mapped_column(Text, primary_key=True)


class Request(Base):
    __tablename__ = "requests"
    __table_args__ = (
        UniqueConstraint("cluster_id", "addressee", "target"),
        CheckConstraint(_in("addressee", ADDRESSEES), name="addressee"),
        CheckConstraint(_in("status", REQUEST_STATUSES), name="status"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    cluster_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey(f"{SCHEMA}.clusters.id", ondelete="CASCADE"), nullable=False
    )
    addressee: Mapped[str] = mapped_column(Text, nullable=False)
    #: тип цели: domain / bot
    target_type: Mapped[str] = mapped_column(Text, nullable=False, server_default="domain", default="domain")
    target: Mapped[str] = mapped_column(Text, nullable=False)
    draft_text: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="draft", default="draft")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    sent_by: Mapped[str | None] = mapped_column(Text)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Domain(Base):
    __tablename__ = "domains"
    __table_args__ = (
        CheckConstraint(_in("status", DOMAIN_STATUSES), name="status"),
        Index("ix_domains_status", "status"),
        {"schema": SCHEMA},
    )

    domain: Mapped[str] = mapped_column(Text, primary_key=True)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="new", default="new")
    #: ["metrika:96170431", "ga:G-…", "gtm:GTM-…", "fb:…"]
    trackers: Mapped[list[str]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    redirect_chain: Mapped[list[str]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    screenshot_sha256: Mapped[str | None] = mapped_column(Text)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: заблокированный домен, с которым общий трекер (для status=mirror и после requested)
    mirror_of: Mapped[str | None] = mapped_column(Text)
    #: HTTP-статус последней проверки (None — не ответил)
    http_status: Mapped[int | None] = mapped_column(Integer)
    reason: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str | None] = mapped_column(Text)
    blocked_at: Mapped[date | None] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class LinkResolution(Base):
    __tablename__ = "link_resolutions"
    __table_args__ = ({"schema": SCHEMA},)

    #: исходный URL (телефоны замаскированы)
    url: Mapped[str] = mapped_column(Text, primary_key=True)
    final_url: Mapped[str | None] = mapped_column(Text)
    redirect_chain: Mapped[list[str]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    #: {"<домен страницы>": ["metrika:…", ...]} — трекеры по доменам страниц, которые удалось прочитать
    trackers: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    #: httpx / sandbox / error / skipped
    via: Mapped[str] = mapped_column(Text, nullable=False)
    http_status: Mapped[int | None] = mapped_column(Integer)
    screenshot_sha256: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
