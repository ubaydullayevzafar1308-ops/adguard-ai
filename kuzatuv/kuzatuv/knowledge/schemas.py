"""DTO модуля knowledge (API и service). Соседи получают их через ``kuzatuv.knowledge.service``."""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

#: Коды признаков из таблицы 7.4 ТЗ — правило может ссылаться только на признак, который считает classificator.
FEATURES: tuple[str, ...] = (
    "forbidden_topic",
    "blocked_domain",
    "similar_to_confirmed",
    "no_reklama_mark",
    "promise",
    "shared_promo_or_bot",
    "obfuscation",
    "credit_no_warning",
    "supplement_discount",
    # сверх таблицы 7.4: реклама темы от организации не из списка проверенных
    "not_in_registry",
    "foreign_price",
    # рассрочка «без процентов» (требование заказчика)
    "zero_installment",
)
RULE_STATUSES: tuple[str, ...] = ("draft", "review", "active", "retired")
TERM_LANGS: tuple[str, ...] = ("uz_lat", "uz_cyr", "ru")

Lang = Literal["uz_lat", "uz_cyr", "ru"]

CODE_RE = re.compile(r"^[a-z][a-z0-9_]{1,63}$")
_CYRILLIC_RE = re.compile(r"[Ѐ-ӿ]")
_SPACES_RE = re.compile(r"\s+")

MSG_ACTIVE_ONLY_BY_APPROVE = (
    "Правило становится активным только после утверждения другим пользователем: POST /v1/rules/{id}/approve"
)


class DTO(BaseModel):
    """База DTO: атрибутный доступ и доступ как к словарю (``rs.version`` и ``rs["version"]``)."""

    model_config = ConfigDict(from_attributes=True)

    def __getitem__(self, key: str) -> Any:
        try:
            return getattr(self, key)
        except AttributeError as exc:
            raise KeyError(key) from exc

    def get(self, key: str, default: Any = None) -> Any:
        return getattr(self, key, default)


# --------------------------------------------------------------------------- валидаторы


def _clean_required(value: Any, field: str) -> str:
    if value is None:
        raise ValueError(f"Поле «{field}» обязательно")
    text = str(value).strip()
    if not text:
        raise ValueError(f"Поле «{field}» не может быть пустым")
    return text


def _clean_optional(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def validate_source_url(value: Any) -> str:
    """Откуда документ: ссылка на любой сайт или пусто, если документ есть только файлом."""
    url = str(value or "").strip()
    parts = urlsplit(url)
    if url and (parts.scheme not in ("http", "https") or not parts.hostname):
        raise ValueError("Ссылка на источник должна начинаться с http:// или https://")
    return url


def validate_code(value: Any, what: str = "code") -> str:
    code = _clean_required(value, what)
    if not CODE_RE.match(code):
        raise ValueError(f"Поле «{what}»: латиница в нижнем регистре, цифры и «_», 2–64 символа, начинается с буквы")
    return code


def validate_feature(value: Any) -> str:
    feature = _clean_required(value, "feature")
    if feature not in FEATURES:
        raise ValueError(f"Неизвестный признак «{feature}». Допустимые признаки (раздел 7.4): {', '.join(FEATURES)}")
    return feature


def clean_term(term: Any, lang: str) -> str:
    text = _SPACES_RE.sub(" ", _clean_required(term, "term"))
    if len(text) > 200:
        raise ValueError("Термин длиннее 200 символов")
    if lang == "uz_lat" and _CYRILLIC_RE.search(text):
        raise ValueError(f"Термин «{text}» содержит кириллицу, а язык указан uz_lat")
    if lang == "uz_cyr" and not _CYRILLIC_RE.search(text):
        raise ValueError(f"Термин «{text}» не содержит кириллицы, а язык указан uz_cyr")
    return text


# --------------------------------------------------------------------------- legal_texts


class LegalTextIn(BaseModel):
    code: str | None = Field(None, description="Стабильный ключ цитаты, напр. zru776_st46")
    law: str = Field(..., description="Закон, напр. «ЗРУ-776 О рекламе»")
    article: str = Field(..., description="Статья, напр. «Статья 46»")
    part: str | None = Field(None, description="Часть / абзац")
    text: str = Field(..., description="Текст нормы")
    url: str = Field("", description="Ссылка на источник, если она есть")
    edition_date: date | None = Field(None, description="Дата редакции")
    verified: bool = Field(False, description="Текст и url сверены человеком с lex.uz")

    @field_validator("law", "article", "text", mode="before")
    @classmethod
    def _required(cls, v: Any, info: Any) -> str:
        return _clean_required(v, info.field_name)

    @field_validator("part", mode="before")
    @classmethod
    def _optional(cls, v: Any) -> str | None:
        return _clean_optional(v)

    @field_validator("code", mode="before")
    @classmethod
    def _code(cls, v: Any) -> str | None:
        return None if _clean_optional(v) is None else validate_code(v)

    @field_validator("url", mode="before")
    @classmethod
    def _url(cls, v: Any) -> str:
        return validate_source_url(v)


class LegalTextPatch(BaseModel):
    code: str | None = None
    law: str | None = None
    article: str | None = None
    part: str | None = None
    text: str | None = None
    url: str | None = None
    edition_date: date | None = None
    verified: bool | None = None

    @field_validator("law", "article", "text", mode="before")
    @classmethod
    def _required(cls, v: Any, info: Any) -> str:
        return _clean_required(v, info.field_name)

    @field_validator("part", mode="before")
    @classmethod
    def _optional(cls, v: Any) -> str | None:
        return _clean_optional(v)

    @field_validator("code", mode="before")
    @classmethod
    def _code(cls, v: Any) -> str | None:
        return None if _clean_optional(v) is None else validate_code(v)

    @field_validator("url", mode="before")
    @classmethod
    def _url(cls, v: Any) -> str:
        return validate_source_url(v)

    @field_validator("verified", mode="before")
    @classmethod
    def _not_null(cls, v: Any) -> Any:
        if v is None:
            raise ValueError("Поле «verified» не может быть null")
        return v


class LegalTextRef(DTO):
    """Цитата статьи для карточки/акта: что показать рядом с признаком."""

    id: int
    code: str | None = None
    law: str
    article: str
    part: str | None = None
    text: str
    url: str
    edition_date: date | None = None
    verified: bool = False


class LegalImportReport(BaseModel):
    """Итог загрузки PDF закона в базу знаний."""

    message: str
    law: str
    url: str
    total: int
    added: int
    changed: int
    unchanged: int
    #: цитаты действующих правил, текста которых нет в загруженной редакции
    quotes_to_check: list[LegalTextRef] = Field(default_factory=list)


class LegalTextOut(LegalTextRef):
    created_at: datetime
    updated_at: datetime


class LegalTextSearchHit(DTO):
    id: int
    code: str | None = None
    law: str
    article: str
    part: str | None = None
    url: str
    edition_date: date | None = None
    verified: bool = False
    #: Фрагмент текста с выделением совпадений ``<b>…</b>`` (ts_headline)
    headline: str
    rank: float


# --------------------------------------------------------------------------- словари


class TermIn(BaseModel):
    term: str
    lang: Lang
    fuzzy: bool = False

    @model_validator(mode="after")
    def _clean(self) -> TermIn:
        self.term = clean_term(self.term, self.lang)
        return self


class TermPatch(BaseModel):
    term: str | None = None
    lang: Lang | None = None
    fuzzy: bool | None = None

    @field_validator("term", "lang", "fuzzy", mode="before")
    @classmethod
    def _not_null(cls, v: Any, info: Any) -> Any:
        if v is None:
            raise ValueError(f"Поле «{info.field_name}» не может быть null")
        return v


class TermOut(DTO):
    id: int
    dictionary_id: int
    term: str
    lang: str
    fuzzy: bool


class TermsReport(DTO):
    added: list[TermOut]
    skipped: list[dict[str, Any]]


class DictionaryIn(BaseModel):
    code: str
    title: str
    terms: list[TermIn] = Field(default_factory=list)

    @field_validator("code", mode="before")
    @classmethod
    def _code(cls, v: Any) -> str:
        return validate_code(v)

    @field_validator("title", mode="before")
    @classmethod
    def _title(cls, v: Any) -> str:
        return _clean_required(v, "title")


class DictionaryPatch(BaseModel):
    code: str | None = None
    title: str | None = None

    @field_validator("code", mode="before")
    @classmethod
    def _code(cls, v: Any) -> str:
        return validate_code(v)

    @field_validator("title", mode="before")
    @classmethod
    def _title(cls, v: Any) -> str:
        return _clean_required(v, "title")


class DictionaryOut(DTO):
    id: int
    code: str
    title: str
    terms_count: int = 0
    terms_by_lang: dict[str, int] = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime
    terms: list[TermOut] | None = None


# --------------------------------------------------------------------------- правила


class RuleIn(BaseModel):
    code: str = Field(..., description="Код правила; повторный POST с тем же code создаёт следующую версию")
    title: str
    feature: str = Field(..., description="Код признака из 7.4")
    weight: int = Field(..., ge=0, le=100)
    params: dict[str, Any] = Field(default_factory=dict)
    legal_text_id: int | None = None
    status: str = Field("draft", description="draft или review; active — только через approve")
    valid_from: datetime | None = None
    valid_to: datetime | None = None

    @field_validator("code", mode="before")
    @classmethod
    def _code(cls, v: Any) -> str:
        return validate_code(v)

    @field_validator("title", mode="before")
    @classmethod
    def _title(cls, v: Any) -> str:
        return _clean_required(v, "title")

    @field_validator("feature", mode="before")
    @classmethod
    def _feature(cls, v: Any) -> str:
        return validate_feature(v)

    @field_validator("status", mode="before")
    @classmethod
    def _status(cls, v: Any) -> str:
        status = _clean_required(v, "status")
        if status == "active":
            raise ValueError(MSG_ACTIVE_ONLY_BY_APPROVE)
        if status not in ("draft", "review"):
            raise ValueError("Новое правило может иметь статус только draft или review")
        return status

    @model_validator(mode="after")
    def _period(self) -> RuleIn:
        if self.valid_from and self.valid_to and self.valid_to <= self.valid_from:
            raise ValueError("valid_to должен быть позже valid_from")
        return self


class RulePatch(BaseModel):
    title: str | None = None
    feature: str | None = None
    weight: int | None = Field(None, ge=0, le=100)
    params: dict[str, Any] | None = None
    legal_text_id: int | None = None
    status: str | None = Field(None, description="draft, review или retired; active — только через approve")
    valid_from: datetime | None = None
    valid_to: datetime | None = None

    @field_validator("title", mode="before")
    @classmethod
    def _title(cls, v: Any) -> str:
        return _clean_required(v, "title")

    @field_validator("feature", mode="before")
    @classmethod
    def _feature(cls, v: Any) -> str:
        return validate_feature(v)

    @field_validator("weight", "params", mode="before")
    @classmethod
    def _not_null(cls, v: Any, info: Any) -> Any:
        if v is None:
            raise ValueError(f"Поле «{info.field_name}» не может быть null")
        return v

    @field_validator("status", mode="before")
    @classmethod
    def _status(cls, v: Any) -> str:
        status = _clean_required(v, "status")
        if status == "active":
            raise ValueError(MSG_ACTIVE_ONLY_BY_APPROVE)
        if status not in ("draft", "review", "retired"):
            raise ValueError("Статус правила: draft, review или retired")
        return status


#: Поля правила, изменение которых у активного/выведенного правила создаёт новую версию.
RULE_CONTENT_FIELDS: tuple[str, ...] = (
    "title",
    "feature",
    "weight",
    "params",
    "legal_text_id",
    "valid_from",
    "valid_to",
)


class RuleOut(DTO):
    id: int
    code: str
    title: str
    feature: str
    weight: int
    params: dict[str, Any]
    legal_text_id: int | None = None
    status: str
    version: int
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    created_by: str
    approved_by: str | None = None
    approved_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    legal_text: LegalTextRef | None = None


# --------------------------------------------------------------------------- наборы правил


class Thresholds(DTO):
    yellow: int = Field(..., ge=0, le=100)
    red: int = Field(..., ge=0, le=100)

    @model_validator(mode="after")
    def _order(self) -> Thresholds:
        if self.yellow >= self.red:
            raise ValueError("Порог yellow должен быть меньше порога red")
        return self


class PublishIn(BaseModel):
    thresholds: Thresholds | None = Field(None, description="По умолчанию — SCORE_YELLOW / SCORE_RED из env")
    comment: str | None = None


class RuleSnapshot(DTO):
    """Правило в составе опубликованного набора (снимок на момент публикации)."""

    id: int
    code: str
    title: str
    feature: str
    weight: int
    params: dict[str, Any]
    version: int
    legal_text_id: int | None = None
    legal_text: LegalTextRef | None = None
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    created_by: str
    approved_by: str | None = None
    approved_at: datetime | None = None


class TermSnapshot(DTO):
    term: str
    lang: str
    fuzzy: bool
    #: ``core.text.normalize_term(term)`` — форма для сравнения с ``normalize(text).clean``
    norm: str


class DictionarySnapshot(DTO):
    id: int
    code: str
    title: str
    terms: list[TermSnapshot]


class RuleSetSummary(DTO):
    version: int
    published_at: datetime
    published_by: str
    comment: str | None = None
    thresholds: Thresholds
    rules_count: int
    dictionaries_count: int


class OrgMember(BaseModel):
    name: str = Field(..., min_length=2, max_length=200)
    city: str | None = Field(None, max_length=100)
    address: str | None = Field(None, max_length=300)
    licensed: str | None = Field(None, max_length=40, description="Когда выдана лицензия, напр. 2024-11")
    note: str | None = Field(None, max_length=300)
    #: телефоны из официального реестра: принимаются номерами, хранятся только HMAC
    phones: list[str] = Field(default_factory=list, max_length=100)
    #: те же официальные номера для просмотра инспектором (контакты организации, не человека)
    contacts: list[str] = Field(default_factory=list, max_length=100)
    inn: str | None = Field(None, pattern=r"^\d{9}$")
    #: подтверждённые каналы организации (username без @)
    channels: list[str] = Field(default_factory=list, max_length=100)


class OrgGroupIn(BaseModel):
    """Группа проверенных организаций."""

    title: str = Field(..., min_length=2, max_length=200)
    topics: list[str] = Field(..., min_length=1, max_length=50, description="Слова, по которым узнаём рекламу темы")
    members: list[OrgMember] = Field(..., min_length=1, max_length=5000)
    source: str | None = Field(None, max_length=500)

    @field_validator("topics")
    @classmethod
    def _topics(cls, v: list[str]) -> list[str]:
        topics = list(dict.fromkeys(t.strip() for t in v if len(t.strip()) >= 3))
        if not topics:
            raise ValueError("Укажите хотя бы одно слово темы (от 3 букв)")
        return topics


class OrgGroupSnapshot(DTO):
    id: int
    title: str
    topics: list[str]
    members: list[OrgMember]


class OrgGroupOut(OrgGroupSnapshot):
    source: str | None = None
    updated_by: str
    updated_at: datetime
    #: список в таком виде уже влияет на баллы (входит в действующий набор правил)
    applied: bool = False


class DocumentOut(BaseModel):
    """Загруженный документ: строка списка «что уже есть в базе знаний»."""

    title: str
    url: str
    items: int
    updated_at: datetime


class RuleSetOut(DTO):
    """Опубликованный набор: ``{version, thresholds, rules, dictionaries}`` (+ метаданные публикации)."""

    version: int
    published_at: datetime
    published_by: str
    comment: str | None = None
    thresholds: Thresholds
    rules: list[RuleSnapshot]
    #: code словаря -> словарь с терминами
    dictionaries: dict[str, DictionarySnapshot]
    org_groups: list[OrgGroupSnapshot] = Field(default_factory=list)

    def rules_for_feature(self, feature: str) -> list[RuleSnapshot]:
        return [r for r in self.rules if r.feature == feature]

    def rule_for_feature(self, feature: str) -> RuleSnapshot | None:
        found = self.rules_for_feature(feature)
        return found[0] if found else None

    def weights(self) -> dict[str, int]:
        """Признак -> вес (если на признак несколько правил — максимальный вес)."""
        out: dict[str, int] = {}
        for rule in self.rules:
            out[rule.feature] = max(out.get(rule.feature, 0), rule.weight)
        return out

    def terms(self, code: str) -> list[TermSnapshot]:
        d = self.dictionaries.get(code)
        return list(d.terms) if d else []
