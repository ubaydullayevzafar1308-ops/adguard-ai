"""Обработчики событий classificator (раздел 8 ТЗ): пересчёт, идемпотентность через inbox, нет зацикливания."""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select, update

from kuzatuv.classificator import service
from kuzatuv.classificator.handlers import register
from kuzatuv.classificator.models import Signal
from kuzatuv.core.events import (
    AD_FLAGGED,
    CASE_CONFIRMED,
    CASE_DISMISSED,
    CLUSTER_UPDATED,
    CREATIVE_GROUPED,
    DOMAIN_STATUS_CHANGED,
    EVENT_SUBSCRIBERS,
    POST_CAPTURED,
    POST_DELETED,
    POST_EDITED,
    RULES_PUBLISHED,
    HandlerRegistry,
    OutboxEvent,
    publish,
)


async def _emit(sessionmaker, type_: str, subject: str, data: dict[str, Any]) -> None:  # type: ignore[no-untyped-def]
    async with sessionmaker() as s:
        await publish(s, type_, subject, data)
        await s.commit()


def _post_data(post_id: int) -> dict[str, Any]:
    return {"post_id": post_id, "channel_id": 1, "username": "syn_test", "message_id": 1000 + post_id}


async def _count(sessionmaker, model=Signal, *where) -> int:  # type: ignore[no-untyped-def]
    async with sessionmaker() as s:
        return int((await s.execute(select(func.count()).select_from(model).where(*where))).scalar())


async def _latest(sessionmaker, post_id: int):  # type: ignore[no-untyped-def]
    async with sessionmaker() as s:
        return await service.get_latest_signal(s, post_id)


def test_registers_all_catalog_subscriptions() -> None:
    reg = HandlerRegistry()
    register(reg)
    expected = {t for t, subs in EVENT_SUBSCRIBERS.items() if "classificator" in subs}
    assert set(reg.event_types) == expected
    assert expected == {
        POST_CAPTURED,
        POST_EDITED,
        POST_DELETED,
        CREATIVE_GROUPED,
        RULES_PUBLISHED,
        CLUSTER_UPDATED,
        DOMAIN_STATUS_CHANGED,
        CASE_CONFIRMED,
        CASE_DISMISSED,
    }


async def test_post_captured_idempotent(sessionmaker, rule_set, make_post, run_outbox, classificator_registry) -> None:  # type: ignore[no-untyped-def]
    make_post(1, "Onlayn kazino: https://luckyspin.example/", links=["https://luckyspin.example/"])
    await _emit(sessionmaker, POST_CAPTURED, "post/syn_test/1001", _post_data(1))
    result = await run_outbox(registry=classificator_registry)
    assert result.failed == 0
    sig = await _latest(sessionmaker, 1)
    assert (sig.score, sig.status, sig.reason) == (60, "red", POST_CAPTURED)
    assert await _count(sessionmaker, OutboxEvent, OutboxEvent.type == AD_FLAGGED) == 1

    # повторная доставка: processed_at = NULL (inbox пропускает) и прямой повторный вызов (дублей нет)
    async with sessionmaker() as s:
        await s.execute(update(OutboxEvent).where(OutboxEvent.type == POST_CAPTURED).values(processed_at=None))
        await s.commit()
    await run_outbox(registry=classificator_registry)
    async with sessionmaker() as s:
        from kuzatuv.classificator.handlers import on_post_captured
        from kuzatuv.core.events import CloudEvent

        row = (await s.execute(select(OutboxEvent).where(OutboxEvent.type == POST_CAPTURED))).scalar_one()
        await on_post_captured(s, CloudEvent.from_outbox(row))
        await s.commit()
    assert await _count(sessionmaker) == 1
    assert await _count(sessionmaker, OutboxEvent, OutboxEvent.type == AD_FLAGGED) == 1


async def test_post_edited_and_deleted(sessionmaker, rule_set, make_post, run_outbox, classificator_registry) -> None:  # type: ignore[no-untyped-def]
    from datetime import UTC, datetime

    make_post(2, "Krossovkalar 350 000 so'm")
    await _emit(sessionmaker, POST_CAPTURED, "post/syn_test/1002", _post_data(2))
    await run_outbox(registry=classificator_registry)
    first = await _latest(sessionmaker, 2)

    make_post(2, "Krossovkalar 350 000 so'm. kafolatlangan daromad!")
    await _emit(sessionmaker, POST_EDITED, "post/syn_test/1002", _post_data(2))
    await run_outbox(registry=classificator_registry)
    edited = await _latest(sessionmaker, 2)
    assert edited.recomputed_from == first.id and edited.score == 40 and edited.reason == POST_EDITED

    make_post(2, "Krossovkalar 350 000 so'm. kafolatlangan daromad!", deleted_to=datetime(2026, 12, 3, tzinfo=UTC))
    await _emit(sessionmaker, POST_DELETED, "post/syn_test/1002", _post_data(2))
    await run_outbox(registry=classificator_registry)
    deleted = await _latest(sessionmaker, 2)
    assert deleted.recomputed_from == edited.id and deleted.context["post_deleted"] is True
    assert deleted.score == edited.score


async def test_creative_grouped_adds_similar(
    sessionmaker, rule_set, make_post, neighbors, run_outbox, classificator_registry
) -> None:  # type: ignore[no-untyped-def]
    make_post(3, "Yangi kazino ochildi! https://luckyspin.example/", links=["https://luckyspin.example/"])
    await _emit(sessionmaker, POST_CAPTURED, "post/syn_test/1003", _post_data(3))
    await run_outbox(registry=classificator_registry)
    assert (await _latest(sessionmaker, 3)).score == 60

    neighbors.similarity[3] = 0.93  # smart_search нашёл креатив из подтверждённого дела
    await _emit(sessionmaker, CREATIVE_GROUPED, "group/1", {"group_id": 1, "post_id": 3, "similarity": 0.93})
    await run_outbox(registry=classificator_registry)
    sig = await _latest(sessionmaker, 3)
    assert sig.score == 95 and sig.status == "red" and "similar_to_confirmed" in sig.feature_codes
    assert await _count(sessionmaker, OutboxEvent, OutboxEvent.type == AD_FLAGGED) == 2  # балл изменился


async def test_cluster_updated_without_changes_no_loop(
    sessionmaker, rule_set, make_post, neighbors, run_outbox, classificator_registry
) -> None:  # type: ignore[no-untyped-def]
    for pid in (4, 5):
        make_post(
            pid, "Onlayn kazino promokod: LUCKY777 https://luckyspin.example/", links=["https://luckyspin.example/"]
        )
        await _emit(sessionmaker, POST_CAPTURED, f"post/syn_test/{1000 + pid}", _post_data(pid))
    await run_outbox(registry=classificator_registry)
    assert await _count(sessionmaker, OutboxEvent, OutboxEvent.type == AD_FLAGGED) == 2

    # graph после ad.flagged обновил кластер, но улики те же → пересчёт без нового сигнала и без ad.flagged
    await _emit(sessionmaker, CLUSTER_UPDATED, "cluster/1", {"cluster_id": 1, "post_ids": [4, 5]})
    await run_outbox(registry=classificator_registry)
    assert await _count(sessionmaker) == 2
    assert await _count(sessionmaker, OutboxEvent, OutboxEvent.type == AD_FLAGGED) == 2

    # теперь промокод встречается в 3 каналах
    neighbors.entity_channels[("promo", "LUCKY777")] = 3
    await _emit(sessionmaker, CLUSTER_UPDATED, "cluster/1", {"cluster_id": 1, "post_ids": [4, 5]})
    await run_outbox(registry=classificator_registry)
    for pid in (4, 5):
        sig = await _latest(sessionmaker, pid)
        assert "shared_promo_or_bot" in sig.feature_codes and sig.score == 75 and sig.reason == CLUSTER_UPDATED


async def test_domain_status_changed(
    sessionmaker, rule_set, make_post, neighbors, run_outbox, classificator_registry
) -> None:  # type: ignore[no-untyped-def]
    make_post(6, "Bonus: https://cdn.mirror.example/x", links=["https://cdn.mirror.example/x"])
    make_post(7, "Boshqa: https://other.example/", links=["https://other.example/"])
    for pid in (6, 7):
        await _emit(sessionmaker, POST_CAPTURED, f"post/syn_test/{1000 + pid}", _post_data(pid))
    await run_outbox(registry=classificator_registry)

    neighbors.domain_statuses["mirror.example"] = "mirror"
    await _emit(
        sessionmaker,
        DOMAIN_STATUS_CHANGED,
        "domain/mirror.example",
        {"domain": "mirror.example", "old_status": "new", "new_status": "mirror"},
    )
    await run_outbox(registry=classificator_registry)
    sig6 = await _latest(sessionmaker, 6)
    assert "blocked_domain" in sig6.feature_codes and sig6.reason == DOMAIN_STATUS_CHANGED
    assert (await _latest(sessionmaker, 7)).reason == POST_CAPTURED  # другой домен — не пересчитан


async def test_rules_published_mode_none(
    sessionmaker, rule_set, make_post, run_outbox, classificator_registry, monkeypatch
) -> None:  # type: ignore[no-untyped-def]
    make_post(8, "Onlayn kazino")
    await _emit(sessionmaker, POST_CAPTURED, "post/syn_test/1008", _post_data(8))
    await run_outbox(registry=classificator_registry)
    monkeypatch.setenv("CLASSIFICATOR_RESCORE_ON_PUBLISH", "none")
    await _emit(sessionmaker, RULES_PUBLISHED, "rule_set/2", {"version": 2})
    await run_outbox(registry=classificator_registry)
    assert await _count(sessionmaker) == 1


async def test_case_confirmed_recomputes_similar(
    sessionmaker, rule_set, make_post, neighbors, run_outbox, classificator_registry
) -> None:  # type: ignore[no-untyped-def]
    make_post(9, "Onlayn kazino")
    make_post(10, "Onlayn kazino")
    for pid in (9, 10):
        await _emit(sessionmaker, POST_CAPTURED, f"post/syn_test/{1000 + pid}", _post_data(pid))
    await run_outbox(registry=classificator_registry)

    neighbors.similar[9] = [
        {"post_id": 10, "similarity": 93.0, "kind": "image"},
        {"post_id": 9, "similarity": 100.0, "kind": "image"},
    ]
    neighbors.similarity[10] = 93.0
    await _emit(sessionmaker, CASE_CONFIRMED, "case/1", {"case_id": 1, "post_id": 9, "signal_id": 1})
    await run_outbox(registry=classificator_registry)
    sig10 = await _latest(sessionmaker, 10)
    assert "similar_to_confirmed" in sig10.feature_codes and sig10.reason == CASE_CONFIRMED and sig10.score == 75
    assert (await _latest(sessionmaker, 9)).reason == POST_CAPTURED

    neighbors.similarity[10] = None  # дело отклонено — сходства с подтверждённым больше нет
    await _emit(sessionmaker, CASE_DISMISSED, "case/1", {"case_id": 1, "post_id": 9, "signal_id": 1})
    await run_outbox(registry=classificator_registry)
    assert (await _latest(sessionmaker, 10)).score == 40
