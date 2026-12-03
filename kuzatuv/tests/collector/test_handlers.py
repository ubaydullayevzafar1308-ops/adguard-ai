"""Подписка collector на ``source.discovered.v1``: новый канал ``source='discovered'``, ``priority='hot'``."""

from __future__ import annotations

from sqlalchemy import func, select, update

from kuzatuv.collector import handlers, service
from kuzatuv.collector.models import Channel
from kuzatuv.core.events import SOURCE_DISCOVERED, HandlerRegistry, OutboxEvent, publish


def _registry() -> HandlerRegistry:
    reg = HandlerRegistry()
    handlers.register(reg)
    return reg


async def test_register() -> None:
    reg = _registry()
    assert [h.name for h in reg.handlers_for(SOURCE_DISCOVERED)] == ["kuzatuv.collector.handlers.on_source_discovered"]


async def test_source_discovered_adds_hot_channel_idempotently(sessionmaker, run_outbox) -> None:  # type: ignore[no-untyped-def]
    async with sessionmaker() as s, s.begin():
        await publish(
            s, SOURCE_DISCOVERED, "channel/new_found", {"username": "New_Found", "reason": "mention", "post_id": 5}
        )
        await publish(
            s, SOURCE_DISCOVERED, "channel/new_found", {"username": "@new_found", "reason": "graph", "post_id": None}
        )
    result = await run_outbox(registry=_registry())
    assert result.failed == 0 and result.processed == 2
    async with sessionmaker() as s:
        ch = await service.get_channel_by_username(s, "new_found")
        assert ch is not None and ch.source == "discovered" and ch.priority == "hot" and ch.enabled
        assert (await s.execute(select(func.count()).select_from(Channel))).scalar_one() == 1

    # повторная доставка того же события (processed_at сброшен) не создаёт дублей
    async with sessionmaker() as s, s.begin():
        await s.execute(update(OutboxEvent).values(processed_at=None))
    await run_outbox(registry=_registry())
    async with sessionmaker() as s:
        assert (await s.execute(select(func.count()).select_from(Channel))).scalar_one() == 1


async def test_synthetic_channel_added_disabled_and_not_polled(sessionmaker, run_outbox) -> None:  # type: ignore[no-untyped-def]
    """``syn_…`` зарезервирован синтетикой (раздел 9): канал создаётся отключённым и в ``channels_due`` не попадает."""
    async with sessionmaker() as s, s.begin():
        await publish(
            s,
            SOURCE_DISCOVERED,
            "channel/syn_profit_signals",
            {"username": "syn_profit_signals", "reason": "mention", "post_id": 7},
        )
        await publish(
            s, SOURCE_DISCOVERED, "channel/real_found", {"username": "real_found", "reason": "mention", "post_id": 7}
        )
    result = await run_outbox(registry=_registry())
    assert result.failed == 0 and result.processed == 2
    async with sessionmaker() as s:
        syn = await service.get_channel_by_username(s, "syn_profit_signals")
        assert syn is not None and syn.source == "discovered" and syn.priority == "hot" and not syn.enabled
        real = await service.get_channel_by_username(s, "real_found")
        assert real is not None and real.enabled
        due = await service.channels_due(s, hot_minutes=0, cold_minutes=0)
        names = {c.username for c in due}
        assert "syn_profit_signals" not in names and "real_found" in names


def test_is_synthetic_username() -> None:
    assert handlers.is_synthetic_username("syn_profit_signals")
    assert handlers.is_synthetic_username("SYN_Bot")
    assert not handlers.is_synthetic_username("daryo")
    assert not handlers.is_synthetic_username("synergy_news")


async def test_existing_channel_not_changed(sessionmaker, run_outbox) -> None:  # type: ignore[no-untyped-def]
    async with sessionmaker() as s, s.begin():
        await service.add_channel(s, "syn_known", source="seed", priority="cold")
        await publish(
            s, SOURCE_DISCOVERED, "channel/syn_known", {"username": "syn_known", "reason": "link", "post_id": 1}
        )
    await run_outbox(registry=_registry())
    async with sessionmaker() as s:
        ch = await service.get_channel_by_username(s, "syn_known")
        assert ch is not None and ch.source == "seed" and ch.priority == "cold"


async def test_invalid_username_skipped_without_retries(sessionmaker, run_outbox) -> None:  # type: ignore[no-untyped-def]
    async with sessionmaker() as s, s.begin():
        await publish(
            s, SOURCE_DISCOVERED, "channel/x", {"username": "https://example.com/x", "reason": "link", "post_id": None}
        )
        await publish(s, SOURCE_DISCOVERED, "channel/none", {"reason": "link", "post_id": None})
    result = await run_outbox(registry=_registry())
    assert result.failed == 0 and result.processed == 2
    async with sessionmaker() as s:
        assert (await s.execute(select(func.count()).select_from(Channel))).scalar_one() == 0


async def test_handler_discovered_by_pipeline_registry() -> None:
    from kuzatuv.workers.pipeline import build_registry

    names = [h.name for h in build_registry().handlers_for(SOURCE_DISCOVERED)]
    assert "kuzatuv.collector.handlers.on_source_discovered" in names
