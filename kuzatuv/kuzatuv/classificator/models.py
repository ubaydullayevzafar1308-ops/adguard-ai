"""Таблицы схемы ``classificator`` (раздел 7.4 ТЗ).

* ``signals`` — сигнал (балл, статус, признаки) для поста. Строки **неизменяемы**: пересчёт создаёт новый
  сигнал, ``recomputed_from`` ссылается на предыдущий; у старых сигналов остаётся своя ``rule_set_version``.
  Статус сигнала — только ``green``/``yellow``/``red``: «нарушение» ставит человек (дело в cases).
* ``labels`` — решения инспекторов по постам (``violation``/``ok``) — материал для ``recalibrate``.
* ``ocr_cache`` — результат OCR картинки по её SHA-256 (OCR дорогой, а пересчёт сигнала частый).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Text,
    func,
)
from sqlalchemy import text as sa_text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from kuzatuv.core.db import Base

SCHEMA = "classificator"

SIGNAL_STATUSES = ("green", "yellow", "red")
LABELS = ("violation", "ok")


class Signal(Base):
    __tablename__ = "signals"
    __table_args__ = (
        CheckConstraint("score >= 0 AND score <= 100", name="score_range"),
        CheckConstraint("status IN ('green', 'yellow', 'red')", name="status_values"),
        Index("ix_signals_post_id_id", "post_id", "id"),
        Index("ix_signals_status", "status"),
        Index("ix_signals_context_domains", sa_text("(context -> 'domains')"), postgresql_using="gin"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    #: collector.posts.id (без FK: схемы разных модулей не связываются внешними ключами)
    post_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    score: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    #: версия knowledge.rule_sets, по которой посчитан сигнал
    rule_set_version: Mapped[int] = mapped_column(Integer, nullable=False)
    #: [{code, weight, rule_id, rule_code, fragment, source: "text"|"ocr", bbox?, media_sha256?, matches, details}]
    features: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, server_default=sa_text("'[]'"))
    #: входы расчёта: проверенные домены, OCR (модель, число слов), флаги нормализации, post_deleted …
    context: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=sa_text("'{}'"))
    #: что вызвало расчёт: тип события (``post.captured.v1`` …), ``manual``, ``api``
    reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    #: id предыдущего сигнала этого поста (пересчёт)
    recomputed_from: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey(f"{SCHEMA}.signals.id", ondelete="SET NULL")
    )


class Label(Base):
    __tablename__ = "labels"
    __table_args__ = (
        CheckConstraint("label IN ('violation', 'ok')", name="label_values"),
        Index("ix_labels_post_id", "post_id"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    post_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    label: Mapped[str] = mapped_column(Text, nullable=False)
    by_user: Mapped[str] = mapped_column(Text, nullable=False)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    #: cases.cases.id, если метка поставлена решением по делу
    case_id: Mapped[int | None] = mapped_column(BigInteger)
    reason: Mapped[str | None] = mapped_column(Text)


class OcrCache(Base):
    __tablename__ = "ocr_cache"
    __table_args__ = {"schema": SCHEMA}

    media_sha256: Mapped[str] = mapped_column(Text, primary_key=True)
    #: [{text, confidence, bbox: [x0, y0, x1, y1]}]
    words: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, server_default=sa_text("'[]'"))
    model: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    version: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
