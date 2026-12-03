"""collector.service: сохранение постов, доказательства в BlobStore, события, идемпотентность, каналы."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select, text

from kuzatuv.collector import service
from kuzatuv.collector.models import Channel, Post
from kuzatuv.core.events import POST_CAPTURED, POST_EDITED, OutboxEvent

T0 = datetime(2026, 12, 2, 20, 0, tzinfo=UTC)


async def _events(session, type_: str | None = None) -> list[OutboxEvent]:  # type: ignore[no-untyped-def]
    stmt = select(OutboxEvent).order_by(OutboxEvent.id)
    if type_:
        stmt = stmt.where(OutboxEvent.type == type_)
    return list((await session.execute(stmt)).scalars())


async def test_ingest_daryo_fixture_saves_all_fields_and_evidence(
    db_session, blob_store, daryo_html, png_bytes
) -> None:  # type: ignore[no-untyped-def]
    images: dict[str, bytes] = {}

    async def loader(url: str) -> bytes:
        images[url] = png_bytes + url.encode()[-8:]  # у каждой картинки свой sha
        return images[url]

    report = await service.ingest_page_html(db_session, "daryo", daryo_html, T0, image_loader=loader)
    await db_session.commit()

    assert report.created == report.parsed == 20 and report.edited == 0
    assert report.images_saved == 20 and report.images_failed == 0
    posts = await service.list_posts(db_session, channel="daryo", limit=100)
    assert len(posts) == 20
    for p in posts:
        assert p.username == "daryo" and p.permalink == f"https://t.me/daryo/{p.message_id}"
        assert p.published_at is not None and p.text_raw and p.views
        assert p.links and p.text_sha256 == hashlib.sha256(p.text_raw.encode()).hexdigest()
        assert p.first_seen_at == p.last_seen_at == T0
        # доказательство: сырой HTML поста лежит в BlobStore под своим SHA-256
        raw_html = await blob_store.get(p.text_html_sha256)
        assert f"Daryo/{p.message_id}" in raw_html.decode()
        assert hashlib.sha256(raw_html).hexdigest() == p.text_html_sha256
        # картинки скачаны сразу и лежат по sha256
        assert len(p.media) == 1
        assert hashlib.sha256(await blob_store.get(p.media[0])).hexdigest() == p.media[0]
        assert p.deleted_from is None and p.deleted_to is None and not p.is_stub

    channel = await service.get_channel_by_username(db_session, "@Daryo")
    assert channel is not None and channel.title == "Daryo | Rasmiy kanal" and channel.subscribers == 537_000

    events = await _events(db_session, POST_CAPTURED)
    assert len(events) == 20
    ev = events[0]
    assert ev.source == "kuzatuv/collector"
    assert ev.subject == f"post/daryo/{ev.data['message_id']}"
    assert {"post_id", "channel_id", "username", "message_id"} <= set(ev.data)


async def test_repeat_ingest_no_duplicates_updates_last_seen_and_views(db_session, blob_store, daryo_html) -> None:  # type: ignore[no-untyped-def]
    await service.ingest_page_html(db_session, "daryo", daryo_html, T0)
    later = T0 + timedelta(minutes=15)
    html2 = daryo_html.replace(">61.1K<", ">70.2K<")
    report = await service.ingest_page_html(db_session, "daryo", html2, later)
    await db_session.commit()

    assert report.created == 0 and report.unchanged == 20 and report.edited == 0
    assert await service.count_posts(db_session) == 20
    assert len(await _events(db_session, POST_CAPTURED)) == 20  # события не дублируются
    assert await _events(db_session, POST_EDITED) == []
    dup = (
        await db_session.execute(
            text(
                "SELECT count(*) FROM (SELECT 1 FROM collector.posts "
                "GROUP BY channel_id, message_id HAVING count(*) > 1) d"
            )
        )
    ).scalar_one()
    assert dup == 0
    first = (await service.list_posts(db_session, channel="daryo", limit=100))[-1]
    assert first.message_id == 139798
    assert first.views == 70_200 and first.last_seen_at == later and first.first_seen_at == T0


async def test_edit_publishes_post_edited(db_session, blob_store, make_page) -> None:  # type: ignore[no-untyped-def]
    await service.ingest_page_html(db_session, "syn_news", make_page("syn_news", [10, 11]), T0)
    before = (await service.list_posts(db_session, channel="syn_news"))[0]
    later = T0 + timedelta(hours=1)
    edited_text = "Post 11 matni — tahrir: kazino bonus @new_promo_bot"
    report = await service.ingest_page_html(
        db_session, "syn_news", make_page("syn_news", [10, 11], texts={11: edited_text}), later
    )
    assert report.edited == 1 and report.unchanged == 1
    post = await service.get_post(db_session, before.id)
    assert post is not None and post.message_id == 11
    assert post.text_raw == edited_text and post.edited_at == later
    assert post.text_sha256 != before.text_sha256 and post.text_html_sha256 != before.text_html_sha256
    assert edited_text in (await blob_store.get(post.text_html_sha256)).decode()
    assert await blob_store.exists(before.text_html_sha256)  # старая версия доказательства не теряется
    assert post.mentions == ["new_promo_bot"]
    (ev,) = await _events(db_session, POST_EDITED)
    assert ev.data["post_id"] == post.id and ev.data["old_text_sha256"] == before.text_sha256
    assert ev.subject == "post/syn_news/11"


async def test_reklama_mark_and_text_raw_kept(db_session, blob_store, make_page) -> None:  # type: ignore[no-untyped-def]
    texts = {1: "Chegirma 30%! #reklama", 2: "Янгиликлар: Тошкентда қор", 3: "advokat salad"}
    await service.ingest_page_html(db_session, "syn_shop", make_page("syn_shop", [1, 2, 3], texts=texts), T0)
    posts = {p.message_id: p for p in await service.list_posts(db_session, channel="syn_shop")}
    assert posts[1].has_reklama_mark is True
    assert posts[2].has_reklama_mark is False and posts[2].text_raw == texts[2]
    assert posts[3].has_reklama_mark is False


async def test_gap_after_min(db_session, blob_store, make_page) -> None:  # type: ignore[no-untyped-def]
    await service.ingest_page_html(db_session, "syn_news", make_page("syn_news", [1, 2, 4], step_minutes=7), T0)
    posts = {p.message_id: p for p in await service.list_posts(db_session, channel="syn_news")}
    assert posts[1].gap_after_min == 7  # до поста 2
    assert posts[2].gap_after_min == 14  # до поста 4 (3 — пропуск)
    assert posts[4].gap_after_min is None  # последний пост
    # новый пост — пересчёт у предыдущего
    await service.ingest_page_html(db_session, "syn_news", make_page("syn_news", [1, 2, 4, 5], step_minutes=7), T0)
    assert (await service.list_posts(db_session, channel="syn_news"))[1].gap_after_min == 7


async def test_phone_not_stored_in_clear_outside_text(db_session, blob_store) -> None:  # type: ignore[no-untyped-def]
    html = """
    <div class="tgme_channel_info"><div class="tgme_channel_info_header_title">Avto +998 90 111 22 33</div></div>
    <div class="tgme_widget_message" data-post="syn_auto/1">
      <div class="tgme_widget_message_text">Sotiladi! +998 90 123 45 67 <a href="tel:+998901234567">qo'ng'iroq</a>
      <a href="https://wa.me/998901234567">WhatsApp</a></div>
      <a class="tgme_widget_message_date"><time datetime="2026-12-01T10:00:00+00:00"></time></a></div>"""
    await service.ingest_page_html(db_session, "syn_auto", html, T0)
    post = (await service.list_posts(db_session, channel="syn_auto"))[0]
    assert "+998 90 123 45 67" in (post.text_raw or "")  # в сыром тексте — как есть
    joined = " ".join(post.links)
    assert "998901234567" not in joined and "***" in joined
    channel = await service.get_channel_by_username(db_session, "syn_auto")
    assert channel is not None and "111 22 33" not in (channel.title or "")


async def test_data_url_images_and_failed_images(db_session, blob_store, make_page, png_bytes) -> None:  # type: ignore[no-untyped-def]
    import base64

    data_url = "data:image/png;base64," + base64.b64encode(png_bytes).decode()
    html = make_page("syn_img", [1, 2], images=True).replace("https://cdn4.telesco.pe/file/syn_img_1.jpg", data_url)

    async def loader(url: str) -> bytes | None:
        return None  # CDN недоступен

    report = await service.ingest_page_html(db_session, "syn_img", html, T0, image_loader=loader)
    posts = {p.message_id: p for p in await service.list_posts(db_session, channel="syn_img")}
    assert posts[1].media == [hashlib.sha256(png_bytes).hexdigest()]
    assert posts[2].media == []  # пост сохранён и без картинки
    assert report.images_saved == 1 and report.images_failed == 1
    meta = await blob_store.meta(posts[1].media[0])
    assert meta.content_type == "image/png"


async def test_channel_alias_username_and_foreign_posts(db_session, blob_store, make_page) -> None:  # type: ignore[no-untyped-def]
    # t.me/s/mashina_bozori отдаёт посты с data-post="moshinabozor/…" (у канала несколько username)
    report = await service.ingest_page_html(db_session, "syn_alias", make_page("syn_primary", [1, 2]), T0)
    assert report.created == 2
    posts = await service.list_posts(db_session, channel="syn_alias")
    assert [p.permalink for p in posts] == ["https://t.me/syn_alias/2", "https://t.me/syn_alias/1"]
    # чужой пост в меньшинстве (не основной username страницы) не сохраняется под этим каналом
    page = make_page("syn_main", [5, 6])
    foreign = make_page("syn_foreign", [7])
    msg = foreign[foreign.index('<div class="tgme_widget_message_wrap') : foreign.index("</section>")]
    report2 = await service.ingest_page_html(db_session, "syn_main", page.replace("</section>", msg + "</section>"), T0)
    assert report2.created == 2
    assert [p.message_id for p in await service.list_posts(db_session, channel="syn_main")] == [6, 5]


# --------------------------------------------------------------------------- каналы


async def test_add_channel_idempotent_and_validation(db_session) -> None:  # type: ignore[no-untyped-def]
    ch, created = await service.add_channel(db_session, "https://t.me/s/Kun_Uz_Test", "committee", "hot", title="Kun")
    assert created and ch.username == "kun_uz_test" and ch.source == "committee" and ch.priority == "hot"
    assert ch.enabled is True and ch.created_at is not None and ch.last_polled_at is None
    again, created2 = await service.add_channel(db_session, "@kun_uz_test", "seed", "cold")
    assert not created2 and again.id == ch.id and again.source == "committee"  # существующий не меняется
    assert await service.channel_exists(db_session, "t.me/kun_uz_test")
    for bad in ("", "ab", "https://example.com/x", "@@@", "kun uz"):
        with pytest.raises(ValueError):
            await service.add_channel(db_session, bad)
    with pytest.raises(ValueError):
        await service.add_channel(db_session, "valid_name", source="instagram")
    with pytest.raises(ValueError):
        await service.add_channel(db_session, "valid_name", priority="warm")


async def test_db_constraints(db_session) -> None:  # type: ignore[no-untyped-def]
    from sqlalchemy.exc import IntegrityError

    db_session.add(Channel(username="bad_priority", priority="warm", source="seed"))
    with pytest.raises(IntegrityError):
        await db_session.flush()
    await db_session.rollback()
    ch, _ = await service.add_channel(db_session, "syn_uniq")
    db_session.add_all(
        [
            Post(channel_id=ch.id, message_id=1, first_seen_at=T0, last_seen_at=T0),
            Post(channel_id=ch.id, message_id=1, first_seen_at=T0, last_seen_at=T0),
        ]
    )
    with pytest.raises(IntegrityError):
        await db_session.flush()


async def test_update_and_list_channels(db_session) -> None:  # type: ignore[no-untyped-def]
    a, _ = await service.add_channel(db_session, "syn_alpha", "seed", "cold", title="Alpha News")
    await service.add_channel(db_session, "syn_beta", "discovered", "hot")
    upd = await service.update_channel(db_session, a.id, {"priority": "hot", "enabled": False, "subscribers": 10})
    assert upd is not None and upd.priority == "hot" and not upd.enabled and upd.subscribers == 10
    assert await service.update_channel(db_session, 999_999, {"enabled": True}) is None
    with pytest.raises(ValueError):
        await service.update_channel(db_session, a.id, {"username": "x"})
    assert [c.username for c in await service.list_channels(db_session, enabled=True)] == ["syn_beta"]
    assert [c.username for c in await service.list_channels(db_session, source="seed")] == ["syn_alpha"]
    assert [c.username for c in await service.list_channels(db_session, q="alpha")] == ["syn_alpha"]
    assert len(await service.list_channels(db_session, priority="hot")) == 2


async def test_channels_due_hot_cold_enabled(db_session) -> None:  # type: ignore[no-untyped-def]
    now = T0
    hot_old, _ = await service.add_channel(db_session, "syn_hot_old", priority="hot")
    hot_new, _ = await service.add_channel(db_session, "syn_hot_new", priority="hot")
    cold_old, _ = await service.add_channel(db_session, "syn_cold_old", priority="cold")
    cold_new, _ = await service.add_channel(db_session, "syn_cold_new", priority="cold")
    never, _ = await service.add_channel(db_session, "syn_never", priority="cold")
    off, _ = await service.add_channel(db_session, "syn_off", priority="hot", enabled=False)
    await service.mark_polled(db_session, hot_old.id, now - timedelta(minutes=16))
    await service.mark_polled(db_session, hot_new.id, now - timedelta(minutes=14))
    await service.mark_polled(db_session, cold_old.id, now - timedelta(minutes=61))
    await service.mark_polled(db_session, cold_new.id, now - timedelta(minutes=59))
    due = await service.channels_due(db_session, now, hot_minutes=15, cold_minutes=60)
    assert [c.username for c in due] == ["syn_never", "syn_hot_old", "syn_cold_old"]
    assert off.id not in {c.id for c in due}  # выключенный канал не опрашивается


async def test_mark_polled_updates_header(db_session) -> None:  # type: ignore[no-untyped-def]
    ch, _ = await service.add_channel(db_session, "syn_head")
    await service.mark_polled(db_session, ch.id, T0, title="Syn Head", subscribers=1500)
    got = await service.get_channel(db_session, ch.id)
    assert got is not None and got.last_polled_at == T0 and got.title == "Syn Head" and got.subscribers == 1500


async def test_get_post_get_posts_permalink_list_since(db_session, blob_store, make_page) -> None:  # type: ignore[no-untyped-def]
    await service.ingest_page_html(db_session, "syn_news", make_page("syn_news", [1, 2, 3], step_minutes=60), T0)
    await service.ingest_page_html(db_session, "syn_other", make_page("syn_other", [9]), T0)
    posts = await service.list_posts(db_session, channel="syn_news")
    assert [p.message_id for p in posts] == [3, 2, 1]  # сначала новые
    ids = [p.id for p in posts]
    assert [p.id for p in await service.get_posts(db_session, [ids[2], 999_999, ids[0]])] == [ids[2], ids[0]]
    assert await service.get_post(db_session, 999_999) is None
    assert await service.post_permalink(db_session, ids[0]) == "https://t.me/syn_news/3"
    assert await service.post_permalink(db_session, 999_999) is None
    since = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)  # make_page: пост 1 в 08:00, 2 в 09:00, 3 в 10:00
    assert [p.message_id for p in await service.list_posts(db_session, channel="syn_news", since=since)] == [3, 2]
    assert len(await service.list_posts(db_session)) == 4
    assert len(await service.list_posts(db_session, since=since)) == 2
    channel = await service.get_channel_by_username(db_session, "syn_news")
    assert channel is not None
    assert len(await service.list_posts(db_session, channel=channel.id)) == 3
    assert await service.list_posts(db_session, channel="unknown_chan") == []


async def test_unknown_message_ids_and_max(db_session, blob_store, make_page) -> None:  # type: ignore[no-untyped-def]
    report = await service.ingest_page_html(db_session, "syn_news", make_page("syn_news", [5, 6]), T0)
    assert await service.unknown_message_ids(db_session, report.channel_id, [5, 6, 7]) == {7}
    assert await service.max_message_id(db_session, report.channel_id) == 6


async def test_seed_channels_csv(db_session) -> None:  # type: ignore[no-untyped-def]
    report = await service.seed_channels(db_session)
    assert report.total >= 50 and report.created == report.total and not report.rejected
    channels = await service.list_channels(db_session)
    assert len(channels) >= 50 and all(c.source == "seed" for c in channels)
    again = await service.seed_channels(db_session)
    assert again.created == 0 and again.skipped == report.total
    total = (await db_session.execute(select(func.count()).select_from(Channel))).scalar_one()
    assert total == report.total


async def test_module_seed_entrypoint(db_session) -> None:  # type: ignore[no-untyped-def]
    from kuzatuv.collector.seed import seed

    msg = await seed(db_session)
    assert "добавлено" in msg
