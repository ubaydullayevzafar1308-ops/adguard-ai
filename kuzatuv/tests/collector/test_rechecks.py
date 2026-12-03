"""M10: перепроверки 1/24/48 ч через ``?embed=1``, удаления с интервалом, альбомы, пропуски в номерах."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from kuzatuv.collector import service
from kuzatuv.collector.parser import EmbedParseError
from kuzatuv.core.events import POST_CAPTURED, POST_DELETED, POST_EDITED, OutboxEvent

PUB = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)  # make_page: первый пост в 08:00


async def _events(session, type_: str) -> list[OutboxEvent]:  # type: ignore[no-untyped-def]
    return list(
        (await session.execute(select(OutboxEvent).where(OutboxEvent.type == type_).order_by(OutboxEvent.id))).scalars()
    )


async def _one_post(db_session, make_page, seen_at: datetime):  # type: ignore[no-untyped-def]
    await service.ingest_page_html(db_session, "syn_news", make_page("syn_news", [100]), seen_at)
    (post,) = await service.list_posts(db_session, channel="syn_news")
    return post


async def test_recheck_schedule_1_24_48_hours(db_session, blob_store, make_page) -> None:  # type: ignore[no-untyped-def]
    post = await _one_post(db_session, make_page, PUB + timedelta(minutes=5))

    async def due_at(delta: timedelta) -> list[int]:
        return [t.post_id for t in await service.posts_due_for_recheck(db_session, PUB + delta)]

    assert await due_at(timedelta(minutes=59)) == []
    assert await due_at(timedelta(hours=1)) == [post.id]
    await service.apply_embed_check(db_session, post.id, _found(make_page), PUB + timedelta(hours=1, minutes=1))
    assert await due_at(timedelta(hours=23)) == []
    assert await due_at(timedelta(hours=24)) == [post.id]
    await service.apply_embed_check(db_session, post.id, _found(make_page), PUB + timedelta(hours=24, minutes=2))
    assert await due_at(timedelta(hours=47)) == []
    assert await due_at(timedelta(hours=48, minutes=30)) == [post.id]
    await service.apply_embed_check(db_session, post.id, _found(make_page), PUB + timedelta(hours=48, minutes=31))
    assert await due_at(timedelta(hours=100)) == []  # три проверки — и хватит
    checks = await service.get_post_checks(db_session, post.id)
    assert [c.result for c in checks] == ["ok", "ok", "ok"]


def _found(make_page) -> str:  # type: ignore[no-untyped-def]
    # embed того же поста: та же разметка сообщения, что в ленте
    from kuzatuv.collector.parser import parse_channel_page

    html = make_page("syn_news", [100])
    post_html = parse_channel_page(html).posts[0].html
    return f"<html><body>{post_html}</body></html>"


async def test_recheck_skips_posts_seen_after_checkpoint(db_session, blob_store, make_page) -> None:  # type: ignore[no-untyped-def]
    # пост впервые увиден через 30 ч после публикации: точки 1 и 24 ч прошли до того, как мы его увидели
    post = await _one_post(db_session, make_page, PUB + timedelta(hours=30))
    assert await service.posts_due_for_recheck(db_session, PUB + timedelta(hours=31)) == []
    due = await service.posts_due_for_recheck(db_session, PUB + timedelta(hours=48))
    assert [t.post_id for t in due] == [post.id] and due[0].username == "syn_news" and due[0].message_id == 100


async def test_embed_not_found_marks_deleted_with_interval(db_session, blob_store, make_page, fixture_html) -> None:  # type: ignore[no-untyped-def]
    seen = PUB + timedelta(minutes=5)
    post = await _one_post(db_session, make_page, seen)
    ok_at = PUB + timedelta(hours=1)
    assert await service.apply_embed_check(db_session, post.id, _found(make_page), ok_at) == "ok"
    gone_at = PUB + timedelta(hours=24)
    result = await service.apply_embed_check(db_session, post.id, fixture_html("embed_not_found.html"), gone_at)
    assert result == "deleted"
    got = await service.get_post(db_session, post.id)
    assert got is not None and got.deleted_from == ok_at and got.deleted_to == gone_at and got.is_deleted
    (ev,) = await _events(db_session, POST_DELETED)
    assert ev.data["post_id"] == post.id and ev.data["stub"] is False
    assert ev.subject == "post/syn_news/100"
    assert [c.result for c in await service.get_post_checks(db_session, post.id)] == ["ok", "deleted"]
    # удалённый пост больше не перепроверяется
    assert await service.posts_due_for_recheck(db_session, PUB + timedelta(hours=49)) == []


async def test_deleted_without_previous_checks_uses_last_seen(db_session, blob_store, make_page, make_embed) -> None:  # type: ignore[no-untyped-def]
    seen = PUB + timedelta(minutes=5)
    post = await _one_post(db_session, make_page, seen)
    at = PUB + timedelta(hours=1)
    assert await service.apply_embed_check(db_session, post.id, make_embed("syn_news", 100, status="not_found"), at)
    got = await service.get_post(db_session, post.id)
    assert got is not None and got.deleted_from == seen and got.deleted_to == at
    # повторное «not found» не публикует второе событие
    await service.apply_embed_check(db_session, post.id, make_embed("syn_news", 100, status="not_found"), at)
    assert len(await _events(db_session, POST_DELETED)) == 1


async def test_embed_album_is_not_deletion(db_session, blob_store, make_page, make_embed) -> None:  # type: ignore[no-untyped-def]
    post = await _one_post(db_session, make_page, PUB)
    embed = make_embed("syn_news", 100, status="album", group_ids=[100, 101, 102])
    assert await service.apply_embed_check(db_session, post.id, embed, PUB + timedelta(hours=1)) == "album"
    got = await service.get_post(db_session, post.id)
    assert got is not None and not got.is_deleted and got.media_group_ids == [100, 101, 102]
    assert await _events(db_session, POST_DELETED) == []


async def test_embed_detects_edit(db_session, blob_store, make_page, make_embed) -> None:  # type: ignore[no-untyped-def]
    post = await _one_post(db_session, make_page, PUB)
    at = PUB + timedelta(hours=1)
    embed = make_embed("syn_news", 100, text="Yangi matn: 1xkazino bonus")
    assert await service.apply_embed_check(db_session, post.id, embed, at) == "edited"
    got = await service.get_post(db_session, post.id)
    assert got is not None and got.text_raw == "Yangi matn: 1xkazino bonus" and got.edited_at == at
    assert len(await _events(db_session, POST_EDITED)) == 1


async def test_embed_garbage_writes_nothing(db_session, blob_store, make_page) -> None:  # type: ignore[no-untyped-def]
    post = await _one_post(db_session, make_page, PUB)
    with pytest.raises(EmbedParseError):
        await service.apply_embed_check(db_session, post.id, "<html>captcha</html>", PUB + timedelta(hours=1))
    assert await service.get_post_checks(db_session, post.id) == []


# --------------------------------------------------------------------------- пропуски в номерах


async def test_find_gaps_respects_albums(db_session, blob_store, fixture_html) -> None:  # type: ignore[no-untyped-def]
    # реальная лента UzReport: 69853 и 69867–69868 — элементы альбомов, 69860 — настоящий пропуск
    await service.ingest_page_html(db_session, "uzreport", fixture_html("uzreport_album.html"), PUB)
    gaps = await service.find_gaps(db_session)
    assert [g.message_id for g in gaps] == [69860]
    gap = gaps[0]
    assert (gap.prev_message_id, gap.next_message_id) == (69859, 69861)
    assert gap.prev_published_at is not None and gap.next_published_at is not None


async def test_find_gaps_ignores_huge_holes(db_session, blob_store, make_page) -> None:  # type: ignore[no-untyped-def]
    await service.ingest_page_html(db_session, "syn_news", make_page("syn_news", [1, 2, 100, 102]), PUB)
    assert [g.message_id for g in await service.find_gaps(db_session)] == [101]


async def test_gap_not_found_creates_stub_with_interval(db_session, blob_store, make_page, make_embed) -> None:  # type: ignore[no-untyped-def]
    await service.ingest_page_html(db_session, "syn_news", make_page("syn_news", [10, 12], step_minutes=10), PUB)
    (gap,) = await service.find_gaps(db_session)
    assert gap.message_id == 11
    at = PUB + timedelta(hours=2)
    assert await service.resolve_gap(db_session, gap, make_embed("syn_news", 11, status="not_found"), at) == "deleted"
    posts = {p.message_id: p for p in await service.list_posts(db_session, channel="syn_news")}
    stub = posts[11]
    assert stub.is_stub and stub.text_raw is None
    assert stub.deleted_from == posts[10].published_at and stub.deleted_to == posts[12].published_at
    (ev,) = await _events(db_session, POST_DELETED)
    assert ev.data["post_id"] == stub.id and ev.data["stub"] is True and ev.subject == "post/syn_news/11"
    assert [c.result for c in await service.get_post_checks(db_session, stub.id)] == ["deleted"]
    assert await service.find_gaps(db_session) == []  # пропуск закрыт
    # заглушка не ломает gap_after_min и не считается постом
    assert posts[10].gap_after_min == 20
    assert await service.count_posts(db_session) == 2
    # повторная проверка не создаёт дубля
    assert await service.resolve_gap(db_session, gap, make_embed("syn_news", 11, status="not_found"), at) == "deleted"
    assert len(await _events(db_session, POST_DELETED)) == 1


async def test_gap_found_ingests_post(db_session, blob_store, make_page, make_embed) -> None:  # type: ignore[no-untyped-def]
    await service.ingest_page_html(db_session, "syn_news", make_page("syn_news", [10, 12]), PUB)
    (gap,) = await service.find_gaps(db_session)
    embed = make_embed("syn_news", 11, text="Topilgan post", published_at=PUB + timedelta(minutes=5))
    assert await service.resolve_gap(db_session, gap, embed, PUB + timedelta(hours=1)) == "found"
    posts = {p.message_id: p for p in await service.list_posts(db_session, channel="syn_news")}
    assert posts[11].text_raw == "Topilgan post" and not posts[11].is_stub
    assert len(await _events(db_session, POST_CAPTURED)) == 3
    assert await service.find_gaps(db_session) == []


async def test_gap_album_merges_into_owner(db_session, blob_store, make_page, fixture_html) -> None:  # type: ignore[no-untyped-def]
    # лента без информации об альбоме: 69852 и 69854, пропуск 69853; embed 69853 — альбом [69852, 69853]
    await service.ingest_page_html(db_session, "uzreport", make_page("UzReport", [69852, 69854]), PUB)
    (gap,) = await service.find_gaps(db_session)
    assert gap.message_id == 69853
    result = await service.resolve_gap(db_session, gap, fixture_html("embed_album.html"), PUB + timedelta(hours=1))
    assert result == "album"
    owner = next(p for p in await service.list_posts(db_session, channel="uzreport") if p.message_id == 69852)
    assert owner.media_group_ids == [69852, 69853]
    assert await service.find_gaps(db_session) == []
    assert await _events(db_session, POST_DELETED) == []
