"""Таблицы схемы ``cases`` (раздел 7.6 ТЗ).

* ``cases`` — дело по посту (одно на пост): очередь инспектора, приоритет ``score × ln(views + 1)``.
  Помимо полей ТЗ хранятся ``score``/``signal_status`` последнего сигнала (фильтр очереди без похода в
  classificator), ``post_deleted_at`` (пост удалён из канала) и ``updated_at``.
* ``decisions`` — решения инспектора (``confirmed``/``dismissed``) с обязательной причиной.
* ``evidence`` — файлы пакета доказательств (sha256 в BlobStore).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy import text as sa_text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from kuzatuv.core.db import Base

SCHEMA = "cases"

CASE_STATUSES = ("new", "in_review", "confirmed", "dismissed")
DECISIONS = ("confirmed", "dismissed")
EVIDENCE_KINDS = ("post_html", "image", "landing_screenshot", "act_pdf", "act_json")


class Case(Base):
    __tablename__ = "cases"
    __table_args__ = (
        CheckConstraint("status IN ('new', 'in_review', 'confirmed', 'dismissed')", name="status_values"),
        UniqueConstraint("post_id"),
        Index("ix_cases_priority", "priority"),
        Index("ix_cases_status", "status"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    #: collector.posts.id (без FK между схемами)
    post_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    #: classificator.signals.id — последний сигнал, по которому обновлялось дело
    signal_id: Mapped[int | None] = mapped_column(BigInteger)
    #: graph.clusters.id
    cluster_id: Mapped[int | None] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="new")
    assignee: Mapped[str | None] = mapped_column(Text)
    priority: Mapped[float] = mapped_column(Float, nullable=False, server_default=sa_text("0"))
    score: Mapped[int] = mapped_column(Integer, nullable=False, server_default=sa_text("0"))
    signal_status: Mapped[str | None] = mapped_column(Text)
    post_deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class Decision(Base):
    __tablename__ = "decisions"
    __table_args__ = (
        CheckConstraint("decision IN ('confirmed', 'dismissed')", name="decision_values"),
        Index("ix_decisions_case_id", "case_id"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    case_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey(f"{SCHEMA}.cases.id", ondelete="CASCADE"), nullable=False
    )
    decision: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    rule_ids: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, server_default=sa_text("'[]'"))
    decided_by: Mapped[str] = mapped_column(Text, nullable=False)
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class Evidence(Base):
    __tablename__ = "evidence"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('post_html', 'image', 'landing_screenshot', 'act_pdf', 'act_json')", name="kind_values"
        ),
        UniqueConstraint("case_id", "kind", "sha256"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    case_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey(f"{SCHEMA}.cases.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    sha256: Mapped[str] = mapped_column(Text, nullable=False)
    #: имя файла в ZIP-пакете
    name: Mapped[str | None] = mapped_column(Text)
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
