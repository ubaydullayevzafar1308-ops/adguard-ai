"""Сиды knowledge (``python -m kuzatuv.seed knowledge``): цитаты законов, словари, 9 правил 7.4, rule_set v1.

Идемпотентно: существующие цитаты (по ``code``), словари (по ``code``), термины (по ``lang + term``) и
правила (по ``code``) не трогаются — правки юриста сидом не перезаписываются. Исключение — ``retired_terms``
словаря в ``dictionaries.json``: термины, явно выведенные из словаря (например, многозначное «tikish/тикиш»
в ``gambling``), удаляются и из уже загруженной БД.

Публикация: если наборов ещё нет — rule_set v1. Если набор уже опубликован, а сид изменил словари (добавил
или удалил термины/словари), публикуется новая версия с порогами действующего набора — иначе classificator
продолжал бы применять старый снимок словарей. Повторный запуск без изменений ничего не публикует.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from kuzatuv.core.db import utcnow

from . import service
from .models import Dictionary, DictionaryTerm, LegalText, Rule
from .schemas import OrgGroupIn, RuleIn, TermIn

SEEDS_DIR = Path(
    os.environ.get("KUZATUV_KNOWLEDGE_SEEDS", Path(__file__).resolve().parents[2] / "data/seeds/knowledge")
)

SEED_CREATED_BY = "seed"
#: Начальный набор правил взят из таблицы 7.4 ТЗ и считается утверждённым при развёртывании.
SEED_APPROVED_BY = "seed-approval"


def _load(name: str, seeds_dir: Path) -> dict[str, Any]:
    return json.loads((seeds_dir / name).read_text(encoding="utf-8"))


def dictionary_terms(item: dict[str, Any]) -> list[TermIn]:
    """Термины словаря из сид-файла: ``fuzzy`` по умолчанию словаря, кроме ``exact_only``."""
    exact = set(item.get("exact_only") or [])
    default = bool(item.get("fuzzy", False))
    return [
        TermIn(term=term, lang=lang, fuzzy=default and term not in exact)
        for lang, terms in item["terms"].items()
        for term in terms
    ]


def retired_terms(item: dict[str, Any]) -> list[tuple[str, str]]:
    """Термины, выведенные из словаря (``retired_terms: {lang: [term, ...]}``), как пары ``(lang, term)``."""
    return [(lang, term) for lang, terms in (item.get("retired_terms") or {}).items() for term in terms]


async def _remove_retired_terms(session: AsyncSession, dictionary_id: int, item: dict[str, Any]) -> int:
    removed = 0
    for lang, term in retired_terms(item):
        term_id = (
            await session.execute(
                select(DictionaryTerm.id).where(
                    DictionaryTerm.dictionary_id == dictionary_id,
                    DictionaryTerm.lang == lang,
                    DictionaryTerm.term == term,
                )
            )
        ).scalar_one_or_none()
        if term_id is not None:
            await service.delete_term(session, dictionary_id, term_id)
            removed += 1
    return removed


async def seed(session: AsyncSession, seeds_dir: Path | None = None) -> dict[str, int]:
    seeds_dir = seeds_dir or SEEDS_DIR
    report = {
        "legal_texts": 0,
        "dictionaries": 0,
        "terms": 0,
        "terms_removed": 0,
        "rules": 0,
        "org_groups": 0,
        "rule_set_version": 0,
    }
    active_before = await service.get_active_rule_set(session)

    # --- цитаты законов
    legal_ids: dict[str, int] = {}
    for item in _load("legal_texts.json", seeds_dir)["legal_texts"]:
        existing = (
            await session.execute(select(LegalText.id).where(LegalText.code == item["code"]))
        ).scalar_one_or_none()
        if existing is None:
            created = await service.create_legal_text(session, item)
            existing = created.id
            report["legal_texts"] += 1
        legal_ids[item["code"]] = existing

    # --- словари и термины
    for item in _load("dictionaries.json", seeds_dir)["dictionaries"]:
        dict_id = (
            await session.execute(select(Dictionary.id).where(Dictionary.code == item["code"]))
        ).scalar_one_or_none()
        if dict_id is None:
            created_dict = await service.create_dictionary(session, {"code": item["code"], "title": item["title"]})
            dict_id = created_dict.id
            report["dictionaries"] += 1
        report["terms_removed"] += await _remove_retired_terms(session, dict_id, item)
        added = await service.add_terms(session, dict_id, dictionary_terms(item))
        report["terms"] += len(added.added)

    # --- правила (сразу active: начальный набор из ТЗ)
    now = utcnow()
    for item in _load("rules.json", seeds_dir)["rules"]:
        if (await session.execute(select(Rule.id).where(Rule.code == item["code"]).limit(1))).first() is not None:
            continue
        legal_code = item["legal_text"]
        if legal_code not in legal_ids:
            raise ValueError(f"Сид правила {item['code']}: цитата «{legal_code}» не найдена в legal_texts.json")
        payload = RuleIn(
            code=item["code"],
            title=item["title"],
            feature=item["feature"],
            weight=item["weight"],
            params=item.get("params") or {},
            legal_text_id=legal_ids[legal_code],
        )
        session.add(
            Rule(
                **payload.model_dump(exclude={"status", "valid_from", "valid_to"}),
                status="active",
                version=1,
                created_by=SEED_CREATED_BY,
                approved_by=SEED_APPROVED_BY,
                approved_at=now,
                valid_from=now,
            )
        )
        report["rules"] += 1
    await session.flush()

    # --- проверенные организации: существующую группу не трогаем, её правит человек
    existing_groups = {g.title for g in await service.list_org_groups(session)}
    for item in _load("org_groups.json", seeds_dir)["org_groups"]:
        if item["title"] not in existing_groups:
            await service.save_org_group(session, OrgGroupIn.model_validate(item), SEED_CREATED_BY)
            report["org_groups"] += 1

    # --- начальный опубликованный набор / переопубликование после правки словарей сидом
    if active_before is None:
        if await service.get_active_version(session) is None:
            published = await service.publish_rule_set(
                session, published_by=SEED_CREATED_BY, comment="Начальный набор правил (сиды, таблица 7.4 ТЗ)"
            )
            report["rule_set_version"] = published.version
    elif any(report[k] for k in ("dictionaries", "terms", "terms_removed", "rules", "org_groups")):
        published = await service.publish_rule_set(
            session,
            published_by=SEED_CREATED_BY,
            thresholds=active_before.thresholds,
            comment=(
                f"Обновление из сидов: +{report['terms']} / −{report['terms_removed']} терминов,"
                f" +{report['rules']} правил, +{report['org_groups']} групп"
                f" (было v{active_before.version})"
            ),
        )
        report["rule_set_version"] = published.version
    return report
