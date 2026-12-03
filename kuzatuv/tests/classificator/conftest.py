"""Фикстуры тестов classificator.

Соседи подменяются детерминированными фейками (модули в ``sys.modules`` с согласованными именами функций из
CONVENTIONS §3.2), чтобы тесты не зависели от готовности graph/smart_search/cases и от ML-моделей:

* ``kuzatuv.collector.service.get_post`` → посты из словаря ``posts`` (PostOut collector'а);
* ``kuzatuv.graph.service`` / ``kuzatuv.smart_search.service`` / ``kuzatuv.cases.service`` → фейки из ``neighbors``;
* ``kuzatuv.inference.service`` → фейк OCR (слова задаёт тест).

Набор правил — настоящий: сиды knowledge (9 правил 7.4, словари) публикуют rule_set v1.
"""

from __future__ import annotations

import json
import sys
import types
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
SEEDS = ROOT / "data" / "seeds" / "knowledge"


class FakeNeighbors:
    """Состояние фейковых соседей; тест меняет поля, сервис читает через согласованные функции."""

    def __init__(self) -> None:
        self.blocked: set[str] = set()
        self.domain_statuses: dict[str, str] = {}
        self.entity_channels: dict[tuple[str, str], int] = {}
        self.evidence: dict[int, dict[str, list[str]]] = {}
        self.similarity: dict[int, float | None] = {}
        self.similar: dict[int, list[dict[str, Any]]] = {}
        self.ocr_words: dict[bytes, list[Any]] = {}
        self.ocr_calls = 0
        self.cases_calls: list[Any] = []
        self.calls: list[tuple[str, tuple[Any, ...]]] = []

    def modules(self) -> dict[str, types.ModuleType]:
        graph = types.ModuleType("kuzatuv.graph.service")
        smart = types.ModuleType("kuzatuv.smart_search.service")
        cases = types.ModuleType("kuzatuv.cases.service")
        inference = types.ModuleType("kuzatuv.inference.service")

        async def is_blocked_or_mirror(session: Any, domain: str) -> bool:
            self.calls.append(("is_blocked_or_mirror", (domain,)))
            return domain in self.blocked

        async def domain_status(session: Any, domain: str) -> dict[str, Any] | None:
            status = self.domain_statuses.get(domain)
            return {"domain": domain, "status": status} if status else None

        async def channels_count_for_entity(session: Any, type_: str, value: str) -> int:
            self.calls.append(("channels_count_for_entity", (type_, value)))
            return self.entity_channels.get((type_, value), 0)

        async def get_post_evidence(session: Any, post_id: int) -> dict[str, list[str]]:
            return self.evidence.get(
                post_id, {"domains": [], "bots": [], "promos": [], "phone_hashes": [], "trackers": []}
            )

        async def max_similarity_to_confirmed(session: Any, post_id: int) -> float | None:
            self.calls.append(("max_similarity_to_confirmed", (post_id,)))
            return self.similarity.get(post_id)

        async def similar_posts(session: Any, post_id: int, limit: int = 20) -> list[dict[str, Any]]:
            return self.similar.get(post_id, [])[:limit]

        async def upsert_from_signal(session: Any, signal: Any) -> None:
            self.cases_calls.append(signal)

        def ocr(image_bytes: bytes) -> list[Any]:
            self.ocr_calls += 1
            return list(self.ocr_words.get(image_bytes, []))

        def available() -> dict[str, bool]:
            return {"ocr": True, "pdq": True, "clip": True, "minhash": True}

        def model_info() -> dict[str, Any]:
            return {"ocr": types.SimpleNamespace(name="fake-ocr", version="test")}

        graph.is_blocked_or_mirror = is_blocked_or_mirror  # type: ignore[attr-defined]
        graph.domain_status = domain_status  # type: ignore[attr-defined]
        graph.channels_count_for_entity = channels_count_for_entity  # type: ignore[attr-defined]
        graph.get_post_evidence = get_post_evidence  # type: ignore[attr-defined]
        smart.max_similarity_to_confirmed = max_similarity_to_confirmed  # type: ignore[attr-defined]
        smart.similar_posts = similar_posts  # type: ignore[attr-defined]
        cases.upsert_from_signal = upsert_from_signal  # type: ignore[attr-defined]
        inference.ocr = ocr  # type: ignore[attr-defined]
        inference.available = available  # type: ignore[attr-defined]
        inference.model_info = model_info  # type: ignore[attr-defined]
        return {
            "kuzatuv.graph.service": graph,
            "kuzatuv.smart_search.service": smart,
            "kuzatuv.cases.service": cases,
            "kuzatuv.inference.service": inference,
        }


@pytest.fixture
def neighbors(monkeypatch: pytest.MonkeyPatch) -> FakeNeighbors:
    fake = FakeNeighbors()
    for name, module in fake.modules().items():
        monkeypatch.setitem(sys.modules, name, module)
    from kuzatuv.classificator import service

    service.clear_rule_set_cache()
    yield fake
    service.clear_rule_set_cache()


@pytest.fixture
def posts(monkeypatch: pytest.MonkeyPatch, neighbors: FakeNeighbors) -> dict[int, Any]:
    """Словарь постов ``{post_id: PostOut}``; ``collector.service.get_post`` читает из него."""
    from kuzatuv.collector import service as collector_service

    store: dict[int, Any] = {}

    async def get_post(session: Any, post_id: int) -> Any:
        return store.get(int(post_id))

    monkeypatch.setattr(collector_service, "get_post", get_post)
    return store


@pytest.fixture
def make_post(posts: dict[int, Any]) -> Callable[..., Any]:
    from kuzatuv.collector.service import PostOut

    def _make(post_id: int, text: str, **kw: Any) -> Any:
        now = datetime(2026, 12, 3, 5, 0, tzinfo=UTC)
        username = kw.pop("username", "syn_test")
        message_id = kw.pop("message_id", 1000 + post_id)
        post = PostOut(
            id=post_id,
            channel_id=kw.pop("channel_id", 1),
            username=username,
            message_id=message_id,
            permalink=f"https://t.me/{username}/{message_id}",
            published_at=now,
            text_raw=text,
            first_seen_at=now,
            last_seen_at=now,
            **kw,
        )
        posts[post_id] = post
        return post

    return _make


@pytest.fixture
async def rule_set(sessionmaker, neighbors: FakeNeighbors) -> int:  # type: ignore[no-untyped-def]
    """Сиды knowledge: 9 правил 7.4, словари, цитаты; опубликован rule_set v1. Возвращает версию."""
    from kuzatuv.knowledge.seed import seed

    async with sessionmaker() as s:
        report = await seed(s)
        await s.commit()
    return int(report["rule_set_version"]) or 1


@pytest.fixture
def classificator_registry():  # type: ignore[no-untyped-def]
    """Реестр только с обработчиками classificator (без соседей — тесты изолированы)."""
    from kuzatuv.classificator.handlers import register
    from kuzatuv.core.events import HandlerRegistry

    reg = HandlerRegistry()
    register(reg)
    return reg


def seed_rule_set_dict(
    version: int = 1, yellow: int = 30, red: int = 60, weights: dict[str, int] | None = None
) -> dict:
    """Набор правил из сид-файлов knowledge как dict формы ``RuleSetOut`` (для чистых тестов без БД)."""
    from kuzatuv.knowledge.seed import dictionary_terms

    rules = json.loads((SEEDS / "rules.json").read_text(encoding="utf-8"))["rules"]
    dicts = json.loads((SEEDS / "dictionaries.json").read_text(encoding="utf-8"))["dictionaries"]
    out_rules = []
    for i, r in enumerate(rules, start=1):
        item = {k: v for k, v in r.items() if k != "legal_text"}
        item["id"] = i
        if weights and r["feature"] in weights:
            item["weight"] = weights[r["feature"]]
        out_rules.append(item)
    return {
        "version": version,
        "thresholds": {"yellow": yellow, "red": red},
        "rules": out_rules,
        "dictionaries": {
            d["code"]: {"code": d["code"], "terms": [t.model_dump() for t in dictionary_terms(d)]} for d in dicts
        },
    }


@pytest.fixture
def rs_factory() -> Callable[..., Any]:
    """``rs_factory(version=1, yellow=30, red=60, weights={...})`` → ``CompiledRuleSet`` из сидов knowledge."""
    from kuzatuv.classificator.scoring import CompiledRuleSet

    def _make(**kw: Any) -> CompiledRuleSet:
        return CompiledRuleSet.from_any(seed_rule_set_dict(**kw))

    return _make
