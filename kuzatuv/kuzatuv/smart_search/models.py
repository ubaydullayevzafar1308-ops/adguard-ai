"""Таблицы схемы ``smart_search`` (раздел 7.2 ТЗ).

По ТЗ: ``image_index``, ``text_index``, ``creative_groups``, ``creative_group_members``. Сверх ТЗ (нужно для
работы логики, пишет только smart_search):

* ``image_posts`` — какие посты содержат картинку (одна и та же картинка, байт в байт, бывает в нескольких
  каналах кампании; ``image_index`` хранит её один раз по ``media_sha256``, ``image_index.post_id`` — первый пост);
* ``image_index.pdq_variants`` — PDQ обрезанных вариантов картинки (устойчивость к обрезке, см. NOTES.md);
* ``matches`` — найденные пары похожих постов (картинка ≥ 72 %, текст Jaccard ≥ 0.8) для «похожих»;
* ``case_decisions`` — решения по делам из ``case.confirmed.v1``/``case.dismissed.v1`` (креативы подтверждённых
  дел для ``max_similarity_to_confirmed``);
* ``discovered_sources`` — каналы, о которых уже опубликован ``source.discovered.v1`` (идемпотентность).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Identity,
    Index,
    Integer,
    LargeBinary,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, BIT, JSONB
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import TypeDecorator

from kuzatuv.core.db import Base

SCHEMA = "smart_search"
CLIP_DIM = 512
PDQ_BITS = 256


class PdqBits(TypeDecorator):
    """``bit(256)`` ⇄ строка из 256 символов '0'/'1' (asyncpg требует ``asyncpg.BitString``)."""

    impl = BIT(PDQ_BITS)
    cache_ok = True

    def process_bind_param(self, value: Any, dialect: Any) -> Any:
        if value is None:
            return None
        if isinstance(value, str):
            if dialect.driver == "asyncpg":
                import asyncpg

                return asyncpg.BitString(value)
            return value
        return value

    def process_result_value(self, value: Any, dialect: Any) -> str | None:
        if value is None:
            return None
        if hasattr(value, "to_int") and hasattr(value, "__len__"):
            return format(value.to_int(), f"0{len(value)}b")
        return "".join(str(value).split())


class ImageIndex(Base):
    """Признаки картинки: PDQ (256 бит + качество), CLIP ViT-B-32 (512), OCR-текст. Одна строка на файл."""

    __tablename__ = "image_index"
    __table_args__ = (
        CheckConstraint("media_sha256 ~ '^[0-9a-f]{64}$'", name="media_sha256_hex"),
        CheckConstraint("pdq_quality BETWEEN 0 AND 100", name="pdq_quality_range"),
        Index(
            "ix_image_index_clip_hnsw",
            "clip",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"clip": "vector_cosine_ops"},
        ),
        {"schema": SCHEMA},
    )

    media_sha256: Mapped[str] = mapped_column(Text, primary_key=True)
    #: первый пост, в котором встретилась картинка (остальные — ``image_posts``)
    post_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    pdq: Mapped[str] = mapped_column(PdqBits, nullable=False)
    pdq_quality: Mapped[int] = mapped_column(Integer, nullable=False)
    clip: Mapped[list[float]] = mapped_column(Vector(CLIP_DIM), nullable=False)
    #: PDQ обрезанных вариантов (``inference.service.pdq_variants`` без элемента 0, который лежит в ``pdq``)
    pdq_variants: Mapped[list[str]] = mapped_column(
        ARRAY(PdqBits), nullable=False, server_default=text("'{}'::bit(256)[]")
    )
    #: текст на картинке (OCR) — для MinHash поста
    ocr_text: Mapped[str | None] = mapped_column(Text)
    #: имя и версия моделей: ``{"pdq": "...", "clip": "...", "ocr": "..."}``
    models: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class ImagePost(Base):
    """Картинка ↔ пост (одна картинка может быть в нескольких постах)."""

    __tablename__ = "image_posts"
    __table_args__ = {"schema": SCHEMA}

    post_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    media_sha256: Mapped[str] = mapped_column(
        Text,
        ForeignKey(f"{SCHEMA}.image_index.media_sha256", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class TextIndex(Base):
    """MinHash (128 перестановок, шинглы по 3 слова) нормализованного текста поста + OCR-текста картинок."""

    __tablename__ = "text_index"
    __table_args__ = (
        Index("ix_text_index_lsh_bands", "lsh_bands", postgresql_using="gin"),
        {"schema": SCHEMA},
    )

    post_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    minhash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    #: нормализованный текст (core.text.normalize), телефоны замаскированы до нормализации
    text_norm: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    #: число слов в text_norm (короткие тексты не склеиваются в группы)
    words: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    #: ключи LSH-корзин MinHash (32 полосы × 4 строки) — отбор кандидатов через GIN ``&&``
    lsh_bands: Mapped[list[int]] = mapped_column(
        ARRAY(BigInteger), nullable=False, server_default=text("'{}'::bigint[]")
    )
    model: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class CreativeGroup(Base):
    """Группа креативов — одна кампания (та же картинка ≥ 88 % или тот же текст Jaccard ≥ 0.8)."""

    __tablename__ = "creative_groups"
    __table_args__ = {"schema": SCHEMA}

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class CreativeGroupMember(Base):
    """Пост в группе: ``similarity`` — сходство (0..100 %) с постом группы, по которому он присоединён."""

    __tablename__ = "creative_group_members"
    __table_args__ = (
        CheckConstraint("similarity BETWEEN 0 AND 100", name="similarity_range"),
        CheckConstraint("kind IN ('image', 'text')", name="kind_allowed"),
        Index("uq_creative_group_members_post_id", "post_id", unique=True),
        {"schema": SCHEMA},
    )

    group_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey(f"{SCHEMA}.creative_groups.id", ondelete="CASCADE"), primary_key=True
    )
    post_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    similarity: Mapped[float] = mapped_column(Float, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    matched_post_id: Mapped[int | None] = mapped_column(BigInteger)
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class Match(Base):
    """Пара похожих постов (хранится в обе стороны). ``similarity`` — проценты 0..100 (текст: Jaccard × 100)."""

    __tablename__ = "matches"
    __table_args__ = (
        CheckConstraint("kind IN ('image', 'text')", name="kind_allowed"),
        CheckConstraint("level IN ('same', 'probable')", name="level_allowed"),
        CheckConstraint("similarity BETWEEN 0 AND 100", name="similarity_range"),
        CheckConstraint("post_id <> other_post_id", name="not_self"),
        {"schema": SCHEMA},
    )

    post_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    other_post_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    kind: Mapped[str] = mapped_column(Text, primary_key=True)
    similarity: Mapped[float] = mapped_column(Float, nullable=False)
    level: Mapped[str] = mapped_column(Text, nullable=False)
    media_sha256: Mapped[str | None] = mapped_column(Text)
    other_media_sha256: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class CaseDecision(Base):
    """Последнее известное решение по делу (из событий cases) — какие посты подтверждены."""

    __tablename__ = "case_decisions"
    __table_args__ = (
        CheckConstraint("status IN ('confirmed', 'dismissed')", name="status_allowed"),
        {"schema": SCHEMA},
    )

    case_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    post_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    signal_id: Mapped[int | None] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class DiscoveredSource(Base):
    """Канал, о котором smart_search уже сообщил событием ``source.discovered.v1``."""

    __tablename__ = "discovered_sources"
    __table_args__ = {"schema": SCHEMA}

    username: Mapped[str] = mapped_column(Text, primary_key=True)
    post_id: Mapped[int | None] = mapped_column(BigInteger)
    via: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
