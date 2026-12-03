"""Таблицы схемы ``knowledge`` (раздел 7.3 ТЗ).

* ``legal_texts`` — цитаты статей законов (url на lex.uz обязателен), ``tsv`` — генерируемый tsvector
  (конфигурация ``simple``) с GIN-индексом для ``websearch_to_tsquery('simple', q)``.
* ``dictionaries`` / ``dictionary_terms`` — словари признаков на uz_lat / uz_cyr / ru.
* ``rules`` — правила скоринга (признак из 7.4, вес, параметры, ссылка на статью), жизненный цикл
  ``draft -> review -> active -> retired``; версия правила = строка с тем же ``code`` и ``version + 1``.
* ``rule_sets`` — неизменяемые опубликованные снимки активных правил и словарей (``version`` PK).
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy import text as sa_text
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column, relationship

from kuzatuv.core.db import Base

SCHEMA = "knowledge"

RULE_STATUSES = ("draft", "review", "active", "retired")
TERM_LANGS = ("uz_lat", "uz_cyr", "ru")

#: Выражение tsvector для полнотекстового поиска (IMMUTABLE: конфигурация приведена к regconfig).
LEGAL_TSV_EXPR = (
    "to_tsvector('simple'::regconfig, "
    "coalesce(law, '') || ' ' || coalesce(article, '') || ' ' || coalesce(part, '') || ' ' || coalesce(text, ''))"
)


#: Источник документа: ссылка на любой сайт или пусто, если документ есть только файлом.
LEGAL_URL_CHECK = "url = '' OR url ~* '^https?://'"


class LegalText(Base):
    __tablename__ = "legal_texts"
    __table_args__ = (
        Index("ix_legal_texts_tsv", "tsv", postgresql_using="gin"),
        CheckConstraint(LEGAL_URL_CHECK, name="url_http"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    #: Стабильный ключ цитаты (для идемпотентных сидов и ссылок из правил), напр. ``zru776_st46``.
    code: Mapped[str | None] = mapped_column(Text, unique=True)
    law: Mapped[str] = mapped_column(Text, nullable=False)
    article: Mapped[str] = mapped_column(Text, nullable=False)
    part: Mapped[str | None] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    edition_date: Mapped[date | None] = mapped_column(Date)
    #: Текст и url сверены человеком с lex.uz (7.3-54). Сиды загружаются с ``false`` до сверки юристом.
    verified: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("false"))
    tsv: Mapped[Any] = mapped_column(TSVECTOR, Computed(LEGAL_TSV_EXPR, persisted=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class OrgGroup(Base):
    """Проверенные организации: кто имеет право рекламировать тему (например, лицензия на умру)."""

    __tablename__ = "org_groups"
    __table_args__ = {"schema": SCHEMA}

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    title: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    #: слова, по которым узнаём рекламу темы: ["umra", "умра"]
    topics: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    #: [{"name": "...", "city": "..."}]
    members: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    source: Mapped[str | None] = mapped_column(Text)
    updated_by: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class Dictionary(Base):
    __tablename__ = "dictionaries"
    __table_args__ = {"schema": SCHEMA}

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    code: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

    terms: Mapped[list[DictionaryTerm]] = relationship(
        back_populates="dictionary",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="(DictionaryTerm.lang, DictionaryTerm.id)",
    )


class DictionaryTerm(Base):
    __tablename__ = "dictionary_terms"
    __table_args__ = (
        UniqueConstraint("dictionary_id", "lang", "term"),
        CheckConstraint("lang IN ('uz_lat', 'uz_cyr', 'ru')", name="lang"),
        CheckConstraint("length(btrim(term)) > 0", name="term_not_empty"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    dictionary_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey(f"{SCHEMA}.dictionaries.id", ondelete="CASCADE"), nullable=False, index=True
    )
    term: Mapped[str] = mapped_column(Text, nullable=False)
    lang: Mapped[str] = mapped_column(Text, nullable=False)
    fuzzy: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("false"))

    dictionary: Mapped[Dictionary] = relationship(back_populates="terms")


class Rule(Base):
    __tablename__ = "rules"
    __table_args__ = (
        UniqueConstraint("code", "version"),
        CheckConstraint("status IN ('draft', 'review', 'active', 'retired')", name="status"),
        CheckConstraint("weight >= 0 AND weight <= 100", name="weight_range"),
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint("valid_to IS NULL OR valid_from IS NULL OR valid_to > valid_from", name="valid_period"),
        CheckConstraint("approved_by IS NULL OR approved_by <> created_by", name="approver_differs"),
        CheckConstraint("status <> 'active' OR approved_by IS NOT NULL", name="active_is_approved"),
        # Не больше одной активной версии правила с данным code.
        Index("uq_rules_code_active", "code", unique=True, postgresql_where=sa_text("status = 'active'")),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    code: Mapped[str] = mapped_column(Text, nullable=False, index=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    feature: Mapped[str] = mapped_column(Text, nullable=False)
    weight: Mapped[int] = mapped_column(Integer, nullable=False)
    params: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=sa_text("'{}'::jsonb"))
    legal_text_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey(f"{SCHEMA}.legal_texts.id", ondelete="RESTRICT"), index=True
    )
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="draft")
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    valid_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    valid_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[str] = mapped_column(Text, nullable=False)
    approved_by: Mapped[str | None] = mapped_column(Text)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

    legal_text: Mapped[LegalText | None] = relationship(lazy="raise")


class RuleSet(Base):
    """Опубликованный снимок. Строки не изменяются и не удаляются: сигналы ссылаются на ``version``."""

    __tablename__ = "rule_sets"
    __table_args__ = {"schema": SCHEMA}

    version: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    published_by: Mapped[str] = mapped_column(Text, nullable=False)
    #: ``{"yellow": 30, "red": 60}``
    thresholds: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    #: Снимок: ``{"rules": [...активные правила...], "dictionaries": {code: {...термины...}}}``
    rules: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    comment: Mapped[str | None] = mapped_column(Text)
