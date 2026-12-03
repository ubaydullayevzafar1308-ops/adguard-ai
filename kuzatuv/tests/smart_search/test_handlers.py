"""Подписки smart_search (раздел 8): post.captured.v1, case.confirmed.v1, case.dismissed.v1 — через outbox."""

from __future__ import annotations

from sqlalchemy import delete, func, select, update

from kuzatuv.core.events import (
    CASE_CONFIRMED,
    CASE_DISMISSED,
    CREATIVE_GROUPED,
    POST_CAPTURED,
    HandlerRegistry,
    InboxRecord,
    OutboxEvent,
    publish,
)
from kuzatuv.smart_search import handlers, service
from kuzatuv.smart_search.models import CaseDecision, CreativeGroupMember, ImageIndex, TextIndex
from kuzatuv.workers.pipeline import build_registry


def _registry() -> HandlerRegistry:
    reg = HandlerRegistry()
    handlers.register(reg)
    return reg


def test_register() -> None:
    reg = _registry()
    assert [h.name for h in reg.handlers_for(POST_CAPTURED)] == ["kuzatuv.smart_search.handlers.on_post_captured"]
    assert [h.name for h in reg.handlers_for(CASE_CONFIRMED)] == ["kuzatuv.smart_search.handlers.on_case_confirmed"]
    assert [h.name for h in reg.handlers_for(CASE_DISMISSED)] == ["kuzatuv.smart_search.handlers.on_case_dismissed"]


def test_pipeline_discovers_smart_search_handlers() -> None:
    reg = build_registry(strict=True)
    names = [h.name for h in reg.handlers_for(POST_CAPTURED)]
    assert "kuzatuv.smart_search.handlers.on_post_captured" in names


async def _captured(session, post_id: int, username: str) -> None:  # type: ignore[no-untyped-def]
    await publish(
        session,
        POST_CAPTURED,
        f"post/{username}/{100 + post_id}",
        {"post_id": post_id, "channel_id": 1, "username": username, "message_id": 100 + post_id},
    )


async def test_post_captured_via_outbox_idempotent(  # type: ignore[no-untyped-def]
    sessionmaker, run_outbox, fake_collector, fake_inference, blob_store, helpers
) -> None:
    h = helpers
    bits, vec = h.random_bits(1), h.random_vector(1)
    a = await blob_store.put(fake_inference.register(h.make_png(1), h.FakeImage(bits, vec)), "image/png")
    b = await blob_store.put(
        fake_inference.register(
            h.make_png(2), h.FakeImage(h.flip_bits(bits, 10), h.blend(vec, h.random_vector(5), 0.1))
        ),
        "image/png",
    )
    fake_collector.add_post(1, "syn_kino_tv", "birinchi", media=[a])
    fake_collector.add_post(2, "syn_qiziqarli", "ikkinchi", media=[b])
    async with sessionmaker() as s, s.begin():
        await _captured(s, 1, "syn_kino_tv")
        await _captured(s, 2, "syn_qiziqarli")
        await publish(s, POST_CAPTURED, "post/x/1", {"channel_id": 1})  # без post_id — пропуск
    result = await run_outbox(registry=_registry())
    assert result.failed == 0 and result.processed == 3 + 2  # + два creative.grouped.v1 (без слушателей здесь)

    async def counts() -> tuple[int, int, int, int]:
        async with sessionmaker() as s:
            return (
                (await s.execute(select(func.count()).select_from(ImageIndex))).scalar_one(),
                (await s.execute(select(func.count()).select_from(TextIndex))).scalar_one(),
                (await s.execute(select(func.count()).select_from(CreativeGroupMember))).scalar_one(),
                (
                    await s.execute(
                        select(func.count()).select_from(OutboxEvent).where(OutboxEvent.type == CREATIVE_GROUPED)
                    )
                ).scalar_one(),
            )

    assert await counts() == (2, 2, 2, 2)

    # повторная доставка (processed_at сброшен, inbox очищен — обработчик вызывается снова) не создаёт дублей
    async with sessionmaker() as s, s.begin():
        await s.execute(update(OutboxEvent).where(OutboxEvent.type == POST_CAPTURED).values(processed_at=None))
        await s.execute(delete(InboxRecord))
    await run_outbox(registry=_registry())
    assert await counts() == (2, 2, 2, 2)


async def test_case_events_update_confirmed_posts(sessionmaker, run_outbox) -> None:  # type: ignore[no-untyped-def]
    async with sessionmaker() as s, s.begin():
        await publish(s, CASE_CONFIRMED, "case/5", {"case_id": 5, "post_id": 42, "signal_id": 9})
        await publish(s, CASE_CONFIRMED, "case/6", {"case_id": 6, "post_id": 43, "signal_id": 10})
        await publish(s, CASE_CONFIRMED, "case/7", {"post_id": 1})  # без case_id — пропуск
    result = await run_outbox(registry=_registry())
    assert result.failed == 0 and result.processed == 3
    async with sessionmaker() as s:
        assert await service.confirmed_post_ids(s) == [42, 43]
        row = await s.get(CaseDecision, 5)
        assert row.status == "confirmed" and row.signal_id == 9 and row.post_id == 42

    async with sessionmaker() as s, s.begin():
        await publish(s, CASE_DISMISSED, "case/6", {"case_id": 6, "post_id": 43, "signal_id": 10})
    await run_outbox(registry=_registry())
    async with sessionmaker() as s:
        assert await service.confirmed_post_ids(s) == [42]
        assert (await s.execute(select(func.count()).select_from(CaseDecision))).scalar_one() == 2
