"""Публичные функции модуля knowledge — единственный вход для соседей (раздел 7.3 ТЗ, CONVENTIONS §3).

Транзакцией владеет вызывающий: функции делают максимум ``flush()``.

Жизненный цикл правила::

    draft ⇄ review ──approve (admin, approved_by ≠ created_by)──▶ active ──▶ retired

* ``active`` выставляет только :func:`approve_rule`; создать или PATCH-нуть правило сразу в ``active`` нельзя.
* Изменение содержимого активного (или выведенного) правила создаёт **новую версию** (та же ``code``,
  ``version + 1``, статус ``draft``); старая версия действует, пока новая не утверждена. Утверждение новой
  версии выводит прежнюю активную из действия (``retired``, ``valid_to = now``).
* :func:`publish_rule_set` собирает снимок всех действующих активных правил и всех словарей в новую
  неизменяемую версию ``rule_sets`` и публикует ``rules.published.v1`` в той же транзакции. Старые версии
  не изменяются — сигналы ссылаются на свою ``rule_set_version``.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from kuzatuv.core.config import get_settings
from kuzatuv.core.db import utcnow
from kuzatuv.core.events import RULES_PUBLISHED, publish
from kuzatuv.core.security import hash_phone
from kuzatuv.core.text import normalize_term

from .models import Dictionary, DictionaryTerm, LegalText, OrgGroup, Rule, RuleSet
from .schemas import FEATURES as FEATURES
from .schemas import RULE_CONTENT_FIELDS, clean_term
from .schemas import RULE_STATUSES as RULE_STATUSES
from .schemas import TERM_LANGS as TERM_LANGS
from .schemas import DictionaryIn as DictionaryIn
from .schemas import DictionaryOut as DictionaryOut
from .schemas import DictionaryPatch as DictionaryPatch
from .schemas import DictionarySnapshot as DictionarySnapshot
from .schemas import DocumentOut as DocumentOut
from .schemas import LegalTextIn as LegalTextIn
from .schemas import LegalTextOut as LegalTextOut
from .schemas import LegalTextPatch as LegalTextPatch
from .schemas import LegalTextRef as LegalTextRef
from .schemas import LegalTextSearchHit as LegalTextSearchHit
from .schemas import OrgGroupIn as OrgGroupIn
from .schemas import OrgGroupOut as OrgGroupOut
from .schemas import OrgGroupSnapshot as OrgGroupSnapshot
from .schemas import RuleIn as RuleIn
from .schemas import RuleOut as RuleOut
from .schemas import RulePatch as RulePatch
from .schemas import RuleSetOut as RuleSetOut
from .schemas import RuleSetSummary as RuleSetSummary
from .schemas import RuleSnapshot as RuleSnapshot
from .schemas import TermIn as TermIn
from .schemas import TermOut as TermOut
from .schemas import TermPatch as TermPatch
from .schemas import TermSnapshot as TermSnapshot
from .schemas import TermsReport as TermsReport
from .schemas import Thresholds as Thresholds

# --------------------------------------------------------------------------- ошибки


class KnowledgeError(Exception):
    """Базовая ошибка модуля (текст — на русском, отдаётся в API)."""


class NotFoundError(KnowledgeError, LookupError):
    """Объект не найден (API: 404)."""


class ConflictError(KnowledgeError):
    """Операция противоречит состоянию (API: 409)."""


class ForbiddenError(KnowledgeError, PermissionError):
    """Операция запрещена этому пользователю (API: 403)."""


MSG_RULE_NOT_FOUND = "Правило не найдено"
MSG_LEGAL_NOT_FOUND = "Цитата закона не найдена"
MSG_DICT_NOT_FOUND = "Словарь не найден"
MSG_TERM_NOT_FOUND = "Термин не найден"
MSG_SAME_APPROVER = "Правило должен утвердить другой пользователь (approved_by ≠ created_by)"

_PUBLISH_LOCK_KEY = 776_7300  # pg_advisory_xact_lock: публикации наборов идут по одной


# =========================================================================== legal_texts


def _legal_out(row: LegalText) -> LegalTextOut:
    return LegalTextOut.model_validate(row)


def _legal_ref(row: LegalText | None) -> LegalTextRef | None:
    return LegalTextRef.model_validate(row) if row is not None else None


async def _legal_row(session: AsyncSession, legal_text_id: int) -> LegalText:
    row = await session.get(LegalText, legal_text_id)
    if row is None:
        raise NotFoundError(MSG_LEGAL_NOT_FOUND)
    return row


async def get_legal_text(session: AsyncSession, legal_text_id: int) -> LegalTextOut | None:
    row = await session.get(LegalText, legal_text_id)
    return _legal_out(row) if row is not None else None


async def get_legal_text_by_code(session: AsyncSession, code: str) -> LegalTextOut | None:
    row = (await session.execute(select(LegalText).where(LegalText.code == code))).scalar_one_or_none()
    return _legal_out(row) if row is not None else None


async def get_legal_texts(session: AsyncSession, ids: Iterable[int]) -> list[LegalTextOut]:
    """Цитаты по списку id (в порядке ``ids``, без несуществующих и повторов)."""
    wanted = list(dict.fromkeys(int(i) for i in ids if i is not None))
    if not wanted:
        return []
    rows = (await session.execute(select(LegalText).where(LegalText.id.in_(wanted)))).scalars().all()
    by_id = {r.id: r for r in rows}
    return [_legal_out(by_id[i]) for i in wanted if i in by_id]


async def list_legal_texts(
    session: AsyncSession, law: str | None = None, limit: int = 100, offset: int = 0
) -> list[LegalTextOut]:
    stmt = select(LegalText).order_by(LegalText.id).limit(limit).offset(offset)
    if law:
        stmt = stmt.where(LegalText.law.ilike(f"%{law}%"))
    return [_legal_out(r) for r in (await session.execute(stmt)).scalars()]


async def _ensure_legal_code_free(session: AsyncSession, code: str | None, exclude_id: int | None = None) -> None:
    if not code:
        return
    stmt = select(LegalText.id).where(LegalText.code == code)
    if exclude_id is not None:
        stmt = stmt.where(LegalText.id != exclude_id)
    if (await session.execute(stmt)).first() is not None:
        raise ConflictError(f"Цитата с кодом «{code}» уже существует")


async def create_legal_text(session: AsyncSession, data: LegalTextIn | dict[str, Any]) -> LegalTextOut:
    payload = data if isinstance(data, LegalTextIn) else LegalTextIn.model_validate(data)
    await _ensure_legal_code_free(session, payload.code)
    row = LegalText(**payload.model_dump())
    session.add(row)
    await session.flush()
    await session.refresh(row)
    return _legal_out(row)


async def update_legal_text(
    session: AsyncSession, legal_text_id: int, data: LegalTextPatch | dict[str, Any]
) -> LegalTextOut:
    patch = data if isinstance(data, LegalTextPatch) else LegalTextPatch.model_validate(data)
    row = await _legal_row(session, legal_text_id)
    changes = patch.model_dump(exclude_unset=True)
    if "code" in changes:
        await _ensure_legal_code_free(session, changes["code"], exclude_id=row.id)
    for key, value in changes.items():
        setattr(row, key, value)
    row.updated_at = utcnow()
    await session.flush()
    await session.refresh(row)  # tsv пересчитан в БД
    return _legal_out(row)


async def delete_legal_text(session: AsyncSession, legal_text_id: int) -> None:
    row = await _legal_row(session, legal_text_id)
    used = (
        await session.execute(select(func.count()).select_from(Rule).where(Rule.legal_text_id == legal_text_id))
    ).scalar_one()
    if used:
        raise ConflictError(f"На цитату ссылаются правила ({used}); сначала измените их")
    await session.delete(row)
    await session.flush()


_HEADLINE_OPTIONS = 'StartSel=<b>, StopSel=</b>, MaxWords=35, MinWords=12, MaxFragments=2, FragmentDelimiter=" … "'

_SEARCH_SQL_TEMPLATE = f"""
    SELECT id, code, law, article, part, url, edition_date, verified,
           ts_headline('simple', text, q, '{_HEADLINE_OPTIONS}') AS headline,
           ts_rank(tsv, q) AS rank
    FROM knowledge.legal_texts, __QUERY__ AS q
    WHERE tsv @@ q
    ORDER BY rank DESC, id
    LIMIT :limit
"""
_WORD_RE = re.compile(r"\w+", re.UNICODE)


async def search_legal_texts(session: AsyncSession, q: str, limit: int = 20) -> list[LegalTextSearchHit]:
    """Полнотекстовый поиск по цитатам: ``websearch_to_tsquery('simple', q)`` + ``ts_headline`` (раздел 7.3).

    Конфигурация ``simple`` не делает стемминга; если точный запрос ничего не нашёл, повторяем его
    как префиксный (``слово:*`` по каждому слову), чтобы «рекламы» находило «реклама»/«рекламу».
    """
    query = (q or "").strip()
    if not query:
        raise ValueError("Пустой поисковый запрос")
    limit = max(1, min(int(limit), 100))
    sql = _SEARCH_SQL_TEMPLATE.replace("__QUERY__", "websearch_to_tsquery('simple', :q)")
    rows = (await session.execute(text(sql), {"q": query, "limit": limit})).mappings().all()
    if not rows:
        words = [w.lower() for w in _WORD_RE.findall(query) if len(w) >= 3]
        if words:
            # слова — только \w, экранирование не нужно; обрезаем окончания (простейший «стемминг»)
            prefix = " & ".join(f"{w[: max(3, len(w) - 2)]}:*" for w in words)
            sql = _SEARCH_SQL_TEMPLATE.replace("__QUERY__", "to_tsquery('simple', :q)")
            rows = (await session.execute(text(sql), {"q": prefix, "limit": limit})).mappings().all()
    return [LegalTextSearchHit.model_validate(dict(r)) for r in rows]


# =========================================================================== словари


def _dict_out(row: Dictionary, counts: dict[str, int], with_terms: bool) -> DictionaryOut:
    return DictionaryOut(
        id=row.id,
        code=row.code,
        title=row.title,
        terms_count=sum(counts.values()),
        terms_by_lang=counts,
        created_at=row.created_at,
        updated_at=row.updated_at,
        terms=[TermOut.model_validate(t) for t in row.terms] if with_terms else None,
    )


async def _term_counts(session: AsyncSession, dictionary_ids: Sequence[int]) -> dict[int, dict[str, int]]:
    out: dict[int, dict[str, int]] = {i: {} for i in dictionary_ids}
    if not dictionary_ids:
        return out
    rows = await session.execute(
        select(DictionaryTerm.dictionary_id, DictionaryTerm.lang, func.count())
        .where(DictionaryTerm.dictionary_id.in_(dictionary_ids))
        .group_by(DictionaryTerm.dictionary_id, DictionaryTerm.lang)
    )
    for dictionary_id, lang, count in rows:
        out[dictionary_id][lang] = count
    return out


async def _dict_row(session: AsyncSession, dictionary_id: int, with_terms: bool = False) -> Dictionary:
    stmt = select(Dictionary).where(Dictionary.id == dictionary_id)
    if with_terms:
        stmt = stmt.options(selectinload(Dictionary.terms))
    row = (await session.execute(stmt)).scalar_one_or_none()
    if row is None:
        raise NotFoundError(MSG_DICT_NOT_FOUND)
    return row


async def list_dictionaries(session: AsyncSession, code: str | None = None) -> list[DictionaryOut]:
    stmt = select(Dictionary).order_by(Dictionary.code)
    if code:
        stmt = stmt.where(Dictionary.code == code)
    rows = (await session.execute(stmt)).scalars().all()
    counts = await _term_counts(session, [r.id for r in rows])
    return [_dict_out(r, counts[r.id], with_terms=False) for r in rows]


async def get_dictionary(session: AsyncSession, dictionary_id: int, with_terms: bool = True) -> DictionaryOut | None:
    try:
        row = await _dict_row(session, dictionary_id, with_terms=with_terms)
    except NotFoundError:
        return None
    counts = await _term_counts(session, [row.id])
    return _dict_out(row, counts[row.id], with_terms=with_terms)


async def get_dictionary_by_code(session: AsyncSession, code: str, with_terms: bool = True) -> DictionaryOut | None:
    row_id = (await session.execute(select(Dictionary.id).where(Dictionary.code == code))).scalar_one_or_none()
    return await get_dictionary(session, row_id, with_terms=with_terms) if row_id is not None else None


async def get_dictionary_terms(session: AsyncSession, code: str, lang: str | None = None) -> list[TermOut]:
    """Текущие (неопубликованные тоже) термины словаря по коду. Для скоринга используйте снимок
    :func:`get_active_rule_set` — он воспроизводим по ``rule_set_version``."""
    stmt = (
        select(DictionaryTerm)
        .join(Dictionary, Dictionary.id == DictionaryTerm.dictionary_id)
        .where(Dictionary.code == code)
        .order_by(DictionaryTerm.lang, DictionaryTerm.id)
    )
    if lang:
        stmt = stmt.where(DictionaryTerm.lang == lang)
    return [TermOut.model_validate(t) for t in (await session.execute(stmt)).scalars()]


async def _ensure_dict_code_free(session: AsyncSession, code: str, exclude_id: int | None = None) -> None:
    stmt = select(Dictionary.id).where(Dictionary.code == code)
    if exclude_id is not None:
        stmt = stmt.where(Dictionary.id != exclude_id)
    if (await session.execute(stmt)).first() is not None:
        raise ConflictError(f"Словарь с кодом «{code}» уже существует")


def _params_mention(value: Any, code: str) -> bool:
    if isinstance(value, str):
        return value == code
    if isinstance(value, dict):
        return any(_params_mention(v, code) for v in value.values())
    if isinstance(value, list | tuple):
        return any(_params_mention(v, code) for v in value)
    return False


async def _rules_using_dictionary(session: AsyncSession, code: str) -> list[str]:
    rows = (await session.execute(select(Rule.code, Rule.version, Rule.params).where(Rule.status != "retired"))).all()
    return [f"{r.code} v{r.version}" for r in rows if _params_mention(r.params, code)]


async def create_dictionary(session: AsyncSession, data: DictionaryIn | dict[str, Any]) -> DictionaryOut:
    payload = data if isinstance(data, DictionaryIn) else DictionaryIn.model_validate(data)
    await _ensure_dict_code_free(session, payload.code)
    row = Dictionary(code=payload.code, title=payload.title)
    session.add(row)
    await session.flush()
    seen: set[tuple[str, str]] = set()
    for term in payload.terms:
        key = (term.lang, term.term)
        if key in seen:
            continue
        seen.add(key)
        session.add(DictionaryTerm(dictionary_id=row.id, term=term.term, lang=term.lang, fuzzy=term.fuzzy))
    await session.flush()
    dictionary_id = row.id
    session.expire(row)  # перечитать вместе с терминами
    return await get_dictionary(session, dictionary_id)  # type: ignore[return-value]


async def update_dictionary(
    session: AsyncSession, dictionary_id: int, data: DictionaryPatch | dict[str, Any]
) -> DictionaryOut:
    patch = data if isinstance(data, DictionaryPatch) else DictionaryPatch.model_validate(data)
    row = await _dict_row(session, dictionary_id)
    changes = patch.model_dump(exclude_unset=True)
    if "code" in changes and changes["code"] != row.code:
        await _ensure_dict_code_free(session, changes["code"], exclude_id=row.id)
        used = await _rules_using_dictionary(session, row.code)
        if used:
            raise ConflictError(f"Код словаря используется в параметрах правил: {', '.join(used)}")
    for key, value in changes.items():
        setattr(row, key, value)
    row.updated_at = utcnow()
    await session.flush()
    return await get_dictionary(session, row.id)  # type: ignore[return-value]


async def delete_dictionary(session: AsyncSession, dictionary_id: int) -> None:
    row = await _dict_row(session, dictionary_id)
    used = await _rules_using_dictionary(session, row.code)
    if used:
        raise ConflictError(f"Словарь используется в параметрах правил: {', '.join(used)}")
    await session.delete(row)
    await session.flush()


async def _term_exists(
    session: AsyncSession, dictionary_id: int, lang: str, term: str, exclude_id: int | None = None
) -> bool:
    stmt = select(DictionaryTerm.id).where(
        DictionaryTerm.dictionary_id == dictionary_id, DictionaryTerm.lang == lang, DictionaryTerm.term == term
    )
    if exclude_id is not None:
        stmt = stmt.where(DictionaryTerm.id != exclude_id)
    return (await session.execute(stmt)).first() is not None


async def _touch_dictionary(session: AsyncSession, dictionary_id: int) -> None:
    row = await session.get(Dictionary, dictionary_id)
    if row is not None:
        row.updated_at = utcnow()


async def add_term(session: AsyncSession, dictionary_id: int, data: TermIn | dict[str, Any]) -> TermOut:
    term = data if isinstance(data, TermIn) else TermIn.model_validate(data)
    await _dict_row(session, dictionary_id)
    if await _term_exists(session, dictionary_id, term.lang, term.term):
        raise ConflictError(f"Термин «{term.term}» ({term.lang}) уже есть в словаре")
    row = DictionaryTerm(dictionary_id=dictionary_id, term=term.term, lang=term.lang, fuzzy=term.fuzzy)
    session.add(row)
    await _touch_dictionary(session, dictionary_id)
    await session.flush()
    return TermOut.model_validate(row)


async def add_terms(session: AsyncSession, dictionary_id: int, terms: Iterable[TermIn | dict[str, Any]]) -> TermsReport:
    """Добавить несколько терминов; уже существующие и повторы пропускаются (с причиной)."""
    await _dict_row(session, dictionary_id)
    added: list[TermOut] = []
    skipped: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for item in terms:
        term = item if isinstance(item, TermIn) else TermIn.model_validate(item)
        key = (term.lang, term.term)
        if key in seen or await _term_exists(session, dictionary_id, term.lang, term.term):
            skipped.append({"term": term.term, "lang": term.lang, "reason": "уже есть в словаре"})
            continue
        seen.add(key)
        row = DictionaryTerm(dictionary_id=dictionary_id, term=term.term, lang=term.lang, fuzzy=term.fuzzy)
        session.add(row)
        await session.flush()
        added.append(TermOut.model_validate(row))
    if added:
        await _touch_dictionary(session, dictionary_id)
        await session.flush()
    return TermsReport(added=added, skipped=skipped)


async def _term_row(session: AsyncSession, dictionary_id: int, term_id: int) -> DictionaryTerm:
    row = await session.get(DictionaryTerm, term_id)
    if row is None or row.dictionary_id != dictionary_id:
        raise NotFoundError(MSG_TERM_NOT_FOUND)
    return row


async def update_term(
    session: AsyncSession, dictionary_id: int, term_id: int, data: TermPatch | dict[str, Any]
) -> TermOut:
    patch = data if isinstance(data, TermPatch) else TermPatch.model_validate(data)
    row = await _term_row(session, dictionary_id, term_id)
    changes = patch.model_dump(exclude_unset=True)
    lang = changes.get("lang", row.lang)
    term = clean_term(changes.get("term", row.term), lang)
    if await _term_exists(session, dictionary_id, lang, term, exclude_id=row.id):
        raise ConflictError(f"Термин «{term}» ({lang}) уже есть в словаре")
    row.term, row.lang = term, lang
    if "fuzzy" in changes:
        row.fuzzy = changes["fuzzy"]
    await _touch_dictionary(session, dictionary_id)
    await session.flush()
    return TermOut.model_validate(row)


async def delete_term(session: AsyncSession, dictionary_id: int, term_id: int) -> None:
    row = await _term_row(session, dictionary_id, term_id)
    await session.delete(row)
    await _touch_dictionary(session, dictionary_id)
    await session.flush()


# =========================================================================== правила


def _rule_out(row: Rule, legal: LegalText | None = None) -> RuleOut:
    data = {c: getattr(row, c) for c in RuleOut.model_fields if c != "legal_text"}
    return RuleOut(**data, legal_text=_legal_ref(legal))


async def _rule_out_loaded(session: AsyncSession, row: Rule) -> RuleOut:
    legal = await session.get(LegalText, row.legal_text_id) if row.legal_text_id is not None else None
    return _rule_out(row, legal)


async def _rule_row(session: AsyncSession, rule_id: int) -> Rule:
    row = await session.get(Rule, rule_id)
    if row is None:
        raise NotFoundError(MSG_RULE_NOT_FOUND)
    return row


async def _rows_out(session: AsyncSession, rows: Sequence[Rule]) -> list[RuleOut]:
    legal_ids = {r.legal_text_id for r in rows if r.legal_text_id is not None}
    legal: dict[int, LegalText] = {}
    if legal_ids:
        found = (await session.execute(select(LegalText).where(LegalText.id.in_(legal_ids)))).scalars()
        legal = {r.id: r for r in found}
    return [_rule_out(r, legal.get(r.legal_text_id) if r.legal_text_id else None) for r in rows]


async def get_rule(session: AsyncSession, rule_id: int) -> RuleOut | None:
    row = await session.get(Rule, rule_id)
    return await _rule_out_loaded(session, row) if row is not None else None


async def get_rules(session: AsyncSession, ids: Iterable[int]) -> list[RuleOut]:
    wanted = list(dict.fromkeys(int(i) for i in ids if i is not None))
    if not wanted:
        return []
    rows = (await session.execute(select(Rule).where(Rule.id.in_(wanted)))).scalars().all()
    by_id = {r.id: r for r in rows}
    return await _rows_out(session, [by_id[i] for i in wanted if i in by_id])


async def list_rules(
    session: AsyncSession,
    status: str | None = None,
    feature: str | None = None,
    code: str | None = None,
    limit: int = 200,
    offset: int = 0,
) -> list[RuleOut]:
    stmt = select(Rule).order_by(Rule.code, Rule.version).limit(limit).offset(offset)
    if status:
        if status not in RULE_STATUSES:
            raise ValueError(f"Статус правила: {', '.join(RULE_STATUSES)}")
        stmt = stmt.where(Rule.status == status)
    if feature:
        stmt = stmt.where(Rule.feature == feature)
    if code:
        stmt = stmt.where(Rule.code == code)
    return await _rows_out(session, (await session.execute(stmt)).scalars().all())


async def get_legal_text_for_rule(session: AsyncSession, rule_id: int) -> LegalTextOut | None:
    """Цитата статьи, на которую ссылается правило (для карточки дела и акта)."""
    row = await session.get(Rule, rule_id)
    if row is None or row.legal_text_id is None:
        return None
    return await get_legal_text(session, row.legal_text_id)


async def get_legal_texts_for_rules(session: AsyncSession, rule_ids: Iterable[int]) -> dict[int, LegalTextOut]:
    """``rule_id -> цитата`` для списка правил (правила без цитаты пропускаются)."""
    wanted = [int(i) for i in rule_ids if i is not None]
    if not wanted:
        return {}
    rows = (
        await session.execute(
            select(Rule.id, LegalText).join(LegalText, LegalText.id == Rule.legal_text_id).where(Rule.id.in_(wanted))
        )
    ).all()
    return {rule_id: _legal_out(legal) for rule_id, legal in rows}


async def _next_rule_version(session: AsyncSession, code: str) -> int:
    current = (await session.execute(select(func.max(Rule.version)).where(Rule.code == code))).scalar_one()
    return (current or 0) + 1


async def _check_legal_ref(session: AsyncSession, legal_text_id: int | None) -> None:
    if legal_text_id is not None and await session.get(LegalText, legal_text_id) is None:
        raise ValueError(f"Цитата закона id={legal_text_id} не найдена")


def _actor(user: str | None) -> str:
    actor = (user or "").strip()
    if not actor:
        raise ValueError("Не указан пользователь (created_by)")
    return actor


async def create_rule(session: AsyncSession, data: RuleIn | dict[str, Any], created_by: str) -> RuleOut:
    """Создать правило (``draft``/``review``). Если правило с таким ``code`` уже есть — это его новая версия."""
    payload = data if isinstance(data, RuleIn) else RuleIn.model_validate(data)
    await _check_legal_ref(session, payload.legal_text_id)
    row = Rule(
        **payload.model_dump(),
        version=await _next_rule_version(session, payload.code),
        created_by=_actor(created_by),
    )
    session.add(row)
    await session.flush()
    await session.refresh(row)
    return await _rule_out_loaded(session, row)


async def create_draft_rule(
    session: AsyncSession,
    *,
    code: str,
    weight: int,
    created_by: str,
    feature: str | None = None,
    title: str | None = None,
    params: dict[str, Any] | None = None,
    legal_text_id: int | None = None,
) -> RuleOut:
    """Черновик правила для утверждения (например, от ``classificator.recalibrate``).

    Не меняет действующие правила. Недостающие поля берутся из последней версии правила ``code``.
    """
    latest = (
        await session.execute(select(Rule).where(Rule.code == code).order_by(Rule.version.desc()).limit(1))
    ).scalar_one_or_none()
    if latest is None and (feature is None or title is None):
        raise ValueError(f"Правила «{code}» нет: укажите feature и title")
    return await create_rule(
        session,
        RuleIn(
            code=code,
            title=title if title is not None else latest.title,  # type: ignore[union-attr]
            feature=feature if feature is not None else latest.feature,  # type: ignore[union-attr]
            weight=weight,
            params=params if params is not None else dict(latest.params if latest else {}),
            legal_text_id=legal_text_id if legal_text_id is not None else (latest.legal_text_id if latest else None),
            status="draft",
        ),
        created_by=created_by,
    )


async def update_rule(session: AsyncSession, rule_id: int, data: RulePatch | dict[str, Any], actor: str) -> RuleOut:
    """Изменить правило.

    * ``draft``/``review`` — правка на месте (в т.ч. смена статуса draft ⇄ review, отказ — retired).
    * ``active``/``retired`` + изменение содержимого — создаётся новая версия (``draft`` или ``review``);
      действующая версия не меняется до утверждения новой.
    * ``active`` + ``status=retired`` — вывод из действия (см. :func:`retire_rule`; в API — только admin).
    * ``active`` в ``status`` не принимается никогда — только :func:`approve_rule`.
    """
    patch = data if isinstance(data, RulePatch) else RulePatch.model_validate(data)
    row = await _rule_row(session, rule_id)
    changes = patch.model_dump(exclude_unset=True)
    if not changes:
        return await _rule_out_loaded(session, row)
    new_status = changes.pop("status", None)
    content = {k: v for k, v in changes.items() if k in RULE_CONTENT_FIELDS}
    if "legal_text_id" in content:
        await _check_legal_ref(session, content["legal_text_id"])

    if row.status in ("draft", "review"):
        for key, value in content.items():
            setattr(row, key, value)
        if row.valid_from and row.valid_to and row.valid_to <= row.valid_from:
            raise ValueError("valid_to должен быть позже valid_from")
        if new_status is not None:
            row.status = new_status
        row.updated_at = utcnow()
        await session.flush()
        return await _rule_out_loaded(session, row)

    # active / retired
    if not content:
        if new_status == "retired" and row.status == "active":
            return await retire_rule(session, rule_id, actor)
        if new_status == row.status:
            return await _rule_out_loaded(session, row)
        if new_status in ("draft", "review"):
            # «Вернуть в работу» = новая версия-черновик с тем же содержимым
            content = {}
        else:
            raise ConflictError("Правило уже выведено из действия")
    if new_status == "retired":
        raise ValueError("Нельзя одновременно изменить содержимое и вывести правило из действия")
    base = {k: getattr(row, k) for k in RULE_CONTENT_FIELDS}
    base.update(content)
    if row.status == "retired" or "valid_to" not in content:
        base["valid_to"] = content.get("valid_to")
    if "valid_from" not in content:
        base["valid_from"] = None  # действует с момента утверждения
    return await create_rule(
        session,
        RuleIn(code=row.code, status=new_status or "draft", **base),
        created_by=actor,
    )


async def approve_rule(session: AsyncSession, rule_id: int, approved_by: str) -> RuleOut:
    """Утвердить правило: ``draft``/``review`` → ``active``. Утверждает другой пользователь (в API — роль admin).

    Прежняя активная версия того же ``code`` выводится из действия. В набор правил изменение попадёт
    после :func:`publish_rule_set`.
    """
    approver = _actor(approved_by)
    row = await _rule_row(session, rule_id)
    if row.status == "active":
        raise ConflictError("Правило уже утверждено")
    if row.status == "retired":
        raise ConflictError("Правило выведено из действия; создайте новую версию")
    if row.created_by == approver:
        raise ForbiddenError(MSG_SAME_APPROVER)
    if row.legal_text_id is None:
        raise ValueError("Нельзя утвердить правило без ссылки на статью закона (legal_text_id)")
    now = utcnow()
    if row.valid_to is not None and row.valid_to <= now:
        raise ValueError("Срок действия правила (valid_to) уже истёк")
    previous = (
        (await session.execute(select(Rule).where(Rule.code == row.code, Rule.status == "active", Rule.id != row.id)))
        .scalars()
        .all()
    )
    for old in previous:
        old.status = "retired"
        if old.valid_to is None or old.valid_to > now:
            old.valid_to = now
        if old.valid_from is not None and old.valid_from >= old.valid_to:
            old.valid_from = None
        old.updated_at = now
    await session.flush()  # уникальный индекс «одна активная версия на code»
    row.status = "active"
    row.approved_by = approver
    row.approved_at = now
    if row.valid_from is None:
        row.valid_from = now
    row.updated_at = now
    await session.flush()
    return await _rule_out_loaded(session, row)


async def retire_rule(session: AsyncSession, rule_id: int, by: str) -> RuleOut:
    """Вывести активное правило из действия (``valid_to = now``). Изменение попадёт в набор после публикации."""
    _actor(by)
    row = await _rule_row(session, rule_id)
    if row.status == "retired":
        raise ConflictError("Правило уже выведено из действия")
    now = utcnow()
    row.status = "retired"
    if row.valid_to is None or row.valid_to > now:
        row.valid_to = now
    if row.valid_from is not None and row.valid_from >= row.valid_to:
        row.valid_from = None
    row.updated_at = now
    await session.flush()
    return await _rule_out_loaded(session, row)


async def delete_rule(session: AsyncSession, rule_id: int) -> None:
    """Удалить черновик (``draft``/``review``). Активные выводятся из действия, история не удаляется."""
    row = await _rule_row(session, rule_id)
    if row.status not in ("draft", "review"):
        raise ConflictError("Удалить можно только черновик; активное правило выводится из действия (retired)")
    await session.delete(row)
    await session.flush()


# =========================================================================== наборы правил


def default_thresholds() -> Thresholds:
    """Пороги по умолчанию из env ``SCORE_YELLOW`` / ``SCORE_RED`` (раздел 5 ТЗ)."""
    s = get_settings()
    return Thresholds(yellow=s.score_yellow, red=s.score_red)


def _rule_set_out(row: RuleSet) -> RuleSetOut:
    snapshot = row.rules or {}
    return RuleSetOut(
        version=row.version,
        published_at=row.published_at,
        published_by=row.published_by,
        comment=row.comment,
        thresholds=Thresholds.model_validate(row.thresholds),
        rules=[RuleSnapshot.model_validate(r) for r in snapshot.get("rules", [])],
        dictionaries={
            code: DictionarySnapshot.model_validate(d) for code, d in (snapshot.get("dictionaries") or {}).items()
        },
        org_groups=[OrgGroupSnapshot.model_validate(g) for g in snapshot.get("org_groups") or []],
    )


async def get_active_rule_set(session: AsyncSession) -> RuleSetOut | None:
    """Действующий набор = последняя опубликованная версия: ``{version, thresholds, rules, dictionaries}``."""
    row = (await session.execute(select(RuleSet).order_by(RuleSet.version.desc()).limit(1))).scalar_one_or_none()
    return _rule_set_out(row) if row is not None else None


async def get_rule_set(session: AsyncSession, version: int) -> RuleSetOut | None:
    """Набор конкретной версии (для воспроизведения старых сигналов)."""
    row = await session.get(RuleSet, version)
    return _rule_set_out(row) if row is not None else None


async def get_active_version(session: AsyncSession) -> int | None:
    return (await session.execute(select(func.max(RuleSet.version)))).scalar_one()


async def get_thresholds(session: AsyncSession) -> Thresholds:
    """Пороги действующего набора; если набор ещё не опубликован — из env."""
    row = (
        await session.execute(select(RuleSet.thresholds).order_by(RuleSet.version.desc()).limit(1))
    ).scalar_one_or_none()
    return Thresholds.model_validate(row) if row is not None else default_thresholds()


async def list_rule_sets(session: AsyncSession, limit: int = 50, offset: int = 0) -> list[RuleSetSummary]:
    rows = (
        await session.execute(select(RuleSet).order_by(RuleSet.version.desc()).limit(limit).offset(offset))
    ).scalars()
    return [
        RuleSetSummary(
            version=r.version,
            published_at=r.published_at,
            published_by=r.published_by,
            comment=r.comment,
            thresholds=Thresholds.model_validate(r.thresholds),
            rules_count=len((r.rules or {}).get("rules") or []),
            dictionaries_count=len((r.rules or {}).get("dictionaries") or {}),
        )
        for r in rows
    ]


async def _effective_active_rules(session: AsyncSession, at: datetime) -> list[Rule]:
    stmt = (
        select(Rule)
        .where(
            Rule.status == "active",
            or_(Rule.valid_from.is_(None), Rule.valid_from <= at),
            or_(Rule.valid_to.is_(None), Rule.valid_to > at),
        )
        .order_by(Rule.feature, Rule.code)
    )
    return list((await session.execute(stmt)).scalars().all())


async def build_snapshot(session: AsyncSession, at: datetime | None = None) -> dict[str, Any]:
    """Снимок действующих активных правил и всех словарей (то, что попадёт в ``rule_sets.rules``)."""
    at = at or utcnow()
    rules = await _effective_active_rules(session, at)
    legal_ids = {r.legal_text_id for r in rules if r.legal_text_id is not None}
    legal = {}
    if legal_ids:
        legal = {
            r.id: r for r in (await session.execute(select(LegalText).where(LegalText.id.in_(legal_ids)))).scalars()
        }
    rule_items = [
        RuleSnapshot(
            id=r.id,
            code=r.code,
            title=r.title,
            feature=r.feature,
            weight=r.weight,
            params=r.params or {},
            version=r.version,
            legal_text_id=r.legal_text_id,
            legal_text=_legal_ref(legal.get(r.legal_text_id)) if r.legal_text_id else None,
            valid_from=r.valid_from,
            valid_to=r.valid_to,
            created_by=r.created_by,
            approved_by=r.approved_by,
            approved_at=r.approved_at,
        ).model_dump(mode="json")
        for r in rules
    ]
    dicts = (
        (await session.execute(select(Dictionary).options(selectinload(Dictionary.terms)).order_by(Dictionary.code)))
        .scalars()
        .all()
    )
    dict_items = {
        d.code: DictionarySnapshot(
            id=d.id,
            code=d.code,
            title=d.title,
            terms=[TermSnapshot(term=t.term, lang=t.lang, fuzzy=t.fuzzy, norm=normalize_term(t.term)) for t in d.terms],
        ).model_dump(mode="json")
        for d in dicts
    }
    groups = (await session.execute(select(OrgGroup).order_by(OrgGroup.id))).scalars()
    group_items = [OrgGroupSnapshot.model_validate(g).model_dump(mode="json") for g in groups]
    return {"rules": rule_items, "dictionaries": dict_items, "org_groups": group_items}


async def publish_rule_set(
    session: AsyncSession,
    published_by: str,
    thresholds: Thresholds | dict[str, Any] | None = None,
    comment: str | None = None,
) -> RuleSetOut:
    """Собрать снимок активных правил и словарей в новую версию ``rule_sets`` и опубликовать
    ``rules.published.v1`` (в той же транзакции). Пороги по умолчанию — из env SCORE_YELLOW/SCORE_RED."""
    actor = _actor(published_by)
    if thresholds is None:
        limits = default_thresholds()
    elif isinstance(thresholds, Thresholds):
        limits = thresholds
    else:
        limits = Thresholds.model_validate(thresholds)
    await session.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _PUBLISH_LOCK_KEY})
    now = utcnow()
    snapshot = await build_snapshot(session, now)
    if not snapshot["rules"]:
        raise ConflictError("Нет действующих утверждённых правил — публиковать нечего")
    version = ((await session.execute(select(func.max(RuleSet.version)))).scalar_one() or 0) + 1
    row = RuleSet(
        version=version,
        published_at=now,
        published_by=actor,
        thresholds=limits.model_dump(mode="json"),
        rules=snapshot,
        comment=(comment or "").strip() or None,
    )
    session.add(row)
    await session.flush()
    await publish(
        session,
        RULES_PUBLISHED,
        f"rule_set/{version}",
        {
            "version": version,
            "published_at": now,
            "thresholds": limits.model_dump(mode="json"),
            "rules_count": len(snapshot["rules"]),
            "dictionaries_count": len(snapshot["dictionaries"]),
        },
    )
    return _rule_set_out(row)


# =========================================================================== документы и проверенные организации


async def list_documents(session: AsyncSession) -> list[DocumentOut]:
    """Что уже есть в базе знаний: документы с числом статей (или страниц)."""
    updated = func.max(LegalText.updated_at)
    rows = await session.execute(
        select(LegalText.law, func.max(LegalText.url), func.count(), updated)
        .group_by(LegalText.law)
        .order_by(updated.desc(), LegalText.law)
    )
    return [DocumentOut(title=t, url=u, items=n, updated_at=d) for t, u, n, d in rows]


async def list_org_groups(session: AsyncSession) -> list[OrgGroupOut]:
    active = await get_active_rule_set(session)

    # правка адреса или примечания на баллы не влияет и нового применения не требует
    def key(g: OrgGroupSnapshot) -> tuple[list[str], set[tuple[str, ...]]]:
        who = {(n.strip(), *sorted(m.phones), *sorted(m.channels)) for m in g.members for n in m.name.split("/")}
        return g.topics, who

    live = {g.id: key(g) for g in active.org_groups} if active else {}
    out = []
    for row in (await session.execute(select(OrgGroup).order_by(OrgGroup.title))).scalars():
        item = OrgGroupOut.model_validate(row)
        item.applied = live.get(row.id) == key(item)
        out.append(item)
    return out


async def save_org_group(session: AsyncSession, data: OrgGroupIn, by: str, group_id: int | None = None) -> OrgGroupOut:
    """Создать группу или заменить её содержимое. На баллы влияет после публикации набора правил."""
    same = (await session.execute(select(OrgGroup.id).where(OrgGroup.title == data.title))).scalar_one_or_none()
    if same is not None and same != group_id:
        raise ConflictError(f"Группа «{data.title}» уже есть")
    row = OrgGroup() if group_id is None else await session.get(OrgGroup, group_id)
    if row is None:
        raise NotFoundError("Группа не найдена")
    values = data.model_dump(mode="json")
    for m in values["members"]:
        m["contacts"] = m["contacts"] or [p for p in m["phones"] if len(p) != 64]
        m["phones"] = [p if len(p) == 64 else hash_phone(p) for p in m["phones"]]
        m["channels"] = [c.lstrip("@").lower() for c in m["channels"]]
    for key, value in values.items():
        setattr(row, key, value)
    row.updated_by, row.updated_at = _actor(by), utcnow()
    session.add(row)
    await session.flush()
    return next(g for g in await list_org_groups(session) if g.id == row.id)


async def delete_org_group(session: AsyncSession, group_id: int) -> None:
    row = await session.get(OrgGroup, group_id)
    if row is None:
        raise NotFoundError("Группа не найдена")
    await session.delete(row)
    await session.flush()
