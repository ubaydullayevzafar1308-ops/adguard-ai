"""smart_search.service на БД с подменённым inference и collector (быстрые тесты, без весов моделей)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

from kuzatuv.core.events import CREATIVE_GROUPED, SOURCE_DISCOVERED, OutboxEvent
from kuzatuv.inference import service as inference
from kuzatuv.smart_search import service
from kuzatuv.smart_search.models import (
    CaseDecision,
    CreativeGroup,
    CreativeGroupMember,
    DiscoveredSource,
    ImageIndex,
    ImagePost,
    Match,
    TextIndex,
)

AD_TEXT = (
    "Yangi kazino ochildi! Ro'yxatdan o'ting va 500 000 so'm bonus oling. Promokod LUCKY777, batafsil botda. "
    "Har kuni yutuqlar va keshbek"
)
LONG_TEXT = (
    AD_TEXT + " Eng yaxshi o'yinlar, tezkor to'lovlar, sodiq mijozlar uchun maxsus sovg'alar va har hafta katta "
    "turnirlar o'tkaziladi"
)


async def _count(session, model, *where) -> int:  # type: ignore[no-untyped-def]
    stmt = select(func.count()).select_from(model)
    if where:
        stmt = stmt.where(*where)
    return (await session.execute(stmt)).scalar_one()


async def _events(session, type_: str) -> list[OutboxEvent]:  # type: ignore[no-untyped-def]
    rows = await session.execute(select(OutboxEvent).where(OutboxEvent.type == type_).order_by(OutboxEvent.id))
    return list(rows.scalars())


@pytest.fixture
async def img(fake_inference, blob_store, helpers):  # type: ignore[no-untyped-def]
    """Креатив A (оригинал, обрезка, водяной знак, «вероятно тот же»), креатив B, шум → {имя: sha256 в BlobStore}."""
    h = helpers
    base_a, base_b, noise = h.random_vector(1), h.random_vector(2), h.random_vector(3)
    bits_a, bits_b = h.random_bits(1), h.random_bits(2)
    specs = {
        # обрезка: одиночный PDQ далеко (70 бит), но обрезанный вариант оригинала близок (12 бит)
        "a_original": h.FakeImage(bits_a, base_a, variants=[h.flip_bits(bits_a, 12, 3)], ocr="KAZINO BONUS 200%"),
        "a_crop": h.FakeImage(h.flip_bits(bits_a, 70, 2), h.blend(base_a, noise, 0.1)),
        "a_watermark": h.FakeImage(h.flip_bits(bits_a, 18, 4), h.blend(base_a, h.random_vector(9), 0.12)),
        "a_probable": h.FakeImage(h.flip_bits(bits_a, 64, 5), h.blend(base_a, h.random_vector(10), 0.3826)),
        "b_original": h.FakeImage(bits_b, base_b),
        "b_crop": h.FakeImage(h.flip_bits(bits_b, 20, 6), h.blend(base_b, noise, 0.1)),
        "noise": h.FakeImage(h.random_bits(7), noise),
    }
    out: dict[str, str] = {}
    for i, (name, spec) in enumerate(specs.items()):
        data = fake_inference.register(h.make_png(100 + i), spec)
        out[name] = await blob_store.put(data, "image/png")
    return out


# --------------------------------------------------------------------------- индексация


async def test_index_post_writes_image_and_text_index(db_session, fake_collector, img, fake_inference) -> None:  # type: ignore[no-untyped-def]
    fake_collector.add_post(
        1, "syn_kino_tv", AD_TEXT + " Tel +998 90 000-00-11", media=[img["a_original"], img["noise"]]
    )
    report = await service.index_post(db_session, 1)
    assert report.found and report.images_total == 2 and report.images_indexed == 2 and report.images_failed == 0
    assert report.text_indexed

    rows = {r.media_sha256: r for r in (await db_session.execute(select(ImageIndex))).scalars()}
    assert set(rows) == {img["a_original"], img["noise"]}
    row = rows[img["a_original"]]
    assert row.post_id == 1
    assert len(row.pdq) == 256 and set(row.pdq) <= {"0", "1"}  # bit(256)
    assert row.pdq_quality == 90
    assert len(row.clip) == 512  # vector(512)
    assert len(row.pdq_variants) == 1 and len(row.pdq_variants[0]) == 256
    assert row.ocr_text == "KAZINO BONUS 200%"
    assert row.models == {"pdq": "fake-pdq 1", "clip": "fake-clip 1"}
    assert await _count(db_session, ImagePost, ImagePost.post_id == 1) == 2

    text = await db_session.get(TextIndex, 1)
    assert text is not None
    # MinHash по нормализованному тексту поста + OCR-тексту картинок; телефон замаскирован
    assert "kazino" in text.text_norm and "bonus 200" in text.text_norm
    assert "000-00-11" not in text.text_norm and "0000011" not in text.text_norm.replace(" ", "")
    expected = service.normalize_for_index(AD_TEXT + " Tel +998 90 000-00-11" + " KAZINO BONUS 200%")
    assert text.text_norm == expected
    assert text.minhash == bytes(inference.minhash(expected)) and len(text.minhash) == 512
    assert len(text.lsh_bands) == 32 and text.words == len(expected.split())
    assert text.model.startswith("datasketch")


async def test_same_file_in_two_posts_indexed_once_and_grouped(db_session, fake_collector, img, fake_inference) -> None:  # type: ignore[no-untyped-def]
    fake_collector.add_post(1, "syn_kino_tv", "Birinchi post", media=[img["a_original"]])
    fake_collector.add_post(2, "syn_futbol_live", "Ikkinchi post", media=[img["a_original"]])
    await service.index_post(db_session, 1)
    calls = fake_inference.calls["pdq_variants"]
    report = await service.index_post(db_session, 2)
    assert fake_inference.calls["pdq_variants"] == calls  # картинка не пересчитывается
    assert report.images_reused == 1 and report.images_indexed == 0
    assert await _count(db_session, ImageIndex) == 1
    assert await _count(db_session, ImagePost) == 2
    assert report.group_id is not None
    assert [(m.post_id, m.similarity, m.level) for m in report.matches] == [(1, 100.0, "same")]


@pytest.mark.parametrize("variant", ["a_crop", "a_watermark"])
async def test_same_campaign_variants_grouped_with_event(db_session, fake_collector, img, variant) -> None:  # type: ignore[no-untyped-def]
    fake_collector.add_post(1, "syn_kino_tv", "Post bir", media=[img["a_original"]])
    fake_collector.add_post(2, "syn_qiziqarli", "Post ikki", media=[img[variant]])
    first = await service.index_post(db_session, 1)
    assert first.group_id is None and first.grouped == []
    report = await service.index_post(db_session, 2)
    assert report.group_id is not None
    match = report.matches[0]
    assert match.post_id == 1 and match.kind == "image" and match.level == "same" and match.similarity >= 88

    members = (await db_session.execute(select(CreativeGroupMember).order_by(CreativeGroupMember.post_id))).scalars()
    members = list(members)
    assert [(m.group_id, m.post_id, m.kind) for m in members] == [
        (report.group_id, 1, "image"),
        (report.group_id, 2, "image"),
    ]
    assert all(m.similarity == pytest.approx(match.similarity) for m in members)
    assert members[0].matched_post_id == 2 and members[1].matched_post_id == 1

    events = await _events(db_session, CREATIVE_GROUPED)
    assert sorted(e.data["post_id"] for e in events) == [1, 2]
    for e in events:
        assert e.subject == f"group/{report.group_id}"
        assert e.source == "kuzatuv/smart_search"
        assert e.data["group_id"] == report.group_id
        assert 0.88 <= e.data["similarity"] <= 1.0  # доля 0..1 (контракт события)


async def test_third_post_joins_existing_group(db_session, fake_collector, img) -> None:  # type: ignore[no-untyped-def]
    fake_collector.add_post(1, "syn_kino_tv", "a", media=[img["a_original"]])
    fake_collector.add_post(2, "syn_qiziqarli", "b", media=[img["a_crop"]])
    fake_collector.add_post(3, "syn_futbol_live", "c", media=[img["a_watermark"]])
    for pid in (1, 2, 3):
        report = await service.index_post(db_session, pid)
    assert await _count(db_session, CreativeGroup) == 1
    assert await _count(db_session, CreativeGroupMember) == 3
    assert [e.post_id for e in report.grouped] == [3]
    assert len(await _events(db_session, CREATIVE_GROUPED)) == 3

    group = await service.get_creative_group(db_session, report.group_id)
    assert group is not None and group.size == 3 and group.channels_count == 3
    assert group.channels == ["syn_kino_tv", "syn_qiziqarli", "syn_futbol_live"]
    assert group.members[0].permalink == "https://t.me/syn_kino_tv/101"
    assert group["size"] == 3  # доступ как к словарю
    by_post = await service.get_group_for_post(db_session, 2)
    assert by_post is not None and by_post.id == group.id
    assert await service.get_group_for_post(db_session, 999) is None
    assert await service.get_creative_group(db_session, 999) is None


async def test_probable_match_not_grouped(db_session, fake_collector, img) -> None:  # type: ignore[no-untyped-def]
    fake_collector.add_post(1, "syn_kino_tv", "a", media=[img["a_original"]])
    fake_collector.add_post(2, "syn_moda_uz", "b", media=[img["a_probable"]])
    await service.index_post(db_session, 1)
    report = await service.index_post(db_session, 2)
    assert report.group_id is None and report.grouped == []
    assert len(report.matches) == 1
    m = report.matches[0]
    assert m.level == "probable" and 72 <= m.similarity < 88 and m.level_label == "вероятно та же"
    # пара хранится в обе стороны
    assert await _count(db_session, Match) == 2
    similar = await service.similar_posts(db_session, 1)
    assert [(s["post_id"], s["kind"], s["level"]) for s in similar] == [(2, "image", "probable")]
    assert similar[0].username == "syn_moda_uz"
    assert await _events(db_session, CREATIVE_GROUPED) == []


async def test_different_images_no_match(db_session, fake_collector, img) -> None:  # type: ignore[no-untyped-def]
    fake_collector.add_post(1, "syn_kino_tv", "a", media=[img["a_original"]])
    fake_collector.add_post(2, "syn_biznes_xabar", "b", media=[img["b_original"]])
    fake_collector.add_post(3, "syn_kitob", "c", media=[img["noise"]])
    for pid in (1, 2, 3):
        report = await service.index_post(db_session, pid)
        assert report.matches == [] and report.group_id is None
    assert await _count(db_session, Match) == 0
    assert await service.similar_posts(db_session, 1) == []


async def test_text_match_groups_posts(db_session, fake_collector) -> None:  # type: ignore[no-untyped-def]
    fake_collector.add_post(1, "syn_biznes_xabar", AD_TEXT)
    fake_collector.add_post(2, "syn_kripto_uz", AD_TEXT.replace("Yangi", "YANGI") + " Shoshiling!")
    fake_collector.add_post(
        3, "syn_kitob", "Ertaga Toshkentda yomg'ir yog'adi, harorat besh daraja bo'ladi deyishmoqda"
    )
    await service.index_post(db_session, 1)
    report = await service.index_post(db_session, 2)
    assert report.group_id is not None
    m = report.matches[0]
    assert m.post_id == 1 and m.kind == "text" and m.level == "same" and m.text_jaccard >= 0.8
    assert m.similarity == pytest.approx(m.text_jaccard * 100, abs=1e-3)
    other = await service.index_post(db_session, 3)
    assert other.matches == [] and other.group_id is None
    events = await _events(db_session, CREATIVE_GROUPED)
    assert {e.data["post_id"] for e in events} == {1, 2} and all(e.data["kind"] == "text" for e in events)


async def test_short_identical_texts_not_grouped(db_session, fake_collector) -> None:  # type: ignore[no-untyped-def]
    fake_collector.add_post(1, "syn_a_chan", "Batafsil havola orqali")
    fake_collector.add_post(2, "syn_b_chan", "Batafsil havola orqali")
    await service.index_post(db_session, 1)
    report = await service.index_post(db_session, 2)
    assert report.matches == [] and report.group_id is None


async def test_index_post_idempotent(db_session, fake_collector, img) -> None:  # type: ignore[no-untyped-def]
    fake_collector.add_post(1, "syn_kino_tv", LONG_TEXT + " @syn_new_found", media=[img["a_original"]])
    fake_collector.add_post(2, "syn_qiziqarli", LONG_TEXT, media=[img["a_crop"]])
    for _ in range(2):
        await service.index_post(db_session, 1)
        await service.index_post(db_session, 2)
    assert await _count(db_session, ImageIndex) == 2
    assert await _count(db_session, ImagePost) == 2
    assert await _count(db_session, TextIndex) == 2
    assert await _count(db_session, Match) == 4  # картинка + текст, в обе стороны
    assert await _count(db_session, CreativeGroup) == 1
    assert await _count(db_session, CreativeGroupMember) == 2
    assert len(await _events(db_session, CREATIVE_GROUPED)) == 2
    assert len(await _events(db_session, SOURCE_DISCOVERED)) == 1
    similar = await service.similar_posts(db_session, 2)
    assert len(similar) == 1 and similar[0].kinds == ["image", "text"]
    assert similar[0].image_similarity >= 88 and similar[0].text_jaccard >= 0.8


async def test_groups_merge_when_post_bridges_them(db_session, fake_collector, img, fake_inference, helpers) -> None:  # type: ignore[no-untyped-def]
    # две группы: A (1, 2) и B (3, 4); пост 5 с картинкой A и текстом B сливает их
    text_b = "FastProfit: kafolatlangan daromad har kuni, 30 foiz bonus, ro'yxatdan o'ting va pul ishlang tez"
    fake_collector.add_post(1, "syn_kino_tv", "a1", media=[img["a_original"]])
    fake_collector.add_post(2, "syn_qiziqarli", "a2", media=[img["a_crop"]])
    fake_collector.add_post(3, "syn_biznes_xabar", text_b, media=[img["b_original"]])
    fake_collector.add_post(4, "syn_kripto_uz", text_b, media=[img["b_crop"]])
    fake_collector.add_post(5, "syn_pul_topish", text_b, media=[img["a_watermark"]])
    for pid in (1, 2, 3, 4):
        await service.index_post(db_session, pid)
    assert await _count(db_session, CreativeGroup) == 2
    g_a = (await service.get_group_for_post(db_session, 1)).id
    report = await service.index_post(db_session, 5)
    assert report.group_id == g_a
    assert await _count(db_session, CreativeGroup) == 1
    group = await service.get_creative_group(db_session, g_a)
    assert sorted(m.post_id for m in group.members) == [1, 2, 3, 4, 5]
    # события: о перенесённых 3, 4 и о новом 5
    assert sorted(e.post_id for e in report.grouped) == [3, 4, 5]
    assert len(await _events(db_session, CREATIVE_GROUPED)) == 4 + 3


async def test_source_discovered_for_unknown_mentioned_channels(db_session, fake_collector, img) -> None:  # type: ignore[no-untyped-def]
    fake_collector.channel("syn_known_chan")
    fake_collector.add_post(
        1,
        "syn_biznes_xabar",
        "Signal: @syn_profit_signals va @syn_known_chan, bot @syn_profit_bot",
        media=[img["b_original"]],
        links=["https://t.me/syn_link_chan", "https://fastprofit.example/x"],
    )
    fake_collector.add_post(2, "syn_kripto_uz", "Kanal @syn_profit_signals", media=[img["b_crop"]])
    first = await service.index_post(db_session, 1)
    assert first.discovered == []  # совпадений ещё нет — нечего склеивать
    report = await service.index_post(db_session, 2)
    assert sorted(report.discovered) == ["syn_link_chan", "syn_profit_signals"]
    events = await _events(db_session, SOURCE_DISCOVERED)
    data = {e.data["username"]: e.data for e in events}
    assert set(data) == {"syn_link_chan", "syn_profit_signals"}  # известный канал и бот не публикуются
    assert data["syn_link_chan"] == {
        "username": "syn_link_chan",
        "reason": "creative",
        "post_id": 1,
        "via": "link",
        "group_id": report.group_id,
    }
    assert data["syn_profit_signals"]["via"] == "mention"
    assert all(e.subject == f"channel/{e.data['username']}" for e in events)
    assert await _count(db_session, DiscoveredSource) == 2
    # повтор и новые посты с тем же упоминанием не дают повторного события
    fake_collector.add_post(3, "syn_pul_topish", "Yana @syn_profit_signals", media=[img["b_original"]])
    await service.index_post(db_session, 3)
    assert len(await _events(db_session, SOURCE_DISCOVERED)) == 2


async def test_max_similarity_to_confirmed(db_session, fake_collector, img) -> None:  # type: ignore[no-untyped-def]
    fake_collector.add_post(1, "syn_kino_tv", "a", media=[img["a_original"]])
    fake_collector.add_post(2, "syn_qiziqarli", "b", media=[img["a_watermark"]])
    fake_collector.add_post(3, "syn_kitob", "c", media=[img["noise"]])
    fake_collector.add_post(4, "syn_matn", "faqat matn")
    for pid in (1, 2, 3, 4):
        await service.index_post(db_session, pid)

    assert await service.max_similarity_to_confirmed(db_session, 2) is None  # нет подтверждённых дел
    t0 = datetime(2026, 12, 3, 5, 0, tzinfo=UTC)
    await service.record_case_decision(db_session, 10, 1, "confirmed", signal_id=7, decided_at=t0)
    value = await service.max_similarity_to_confirmed(db_session, 2)
    assert value is not None and value >= 88
    noise = await service.max_similarity_to_confirmed(db_session, 3)
    assert noise is not None and noise < 72
    assert await service.max_similarity_to_confirmed(db_session, 4) is None  # у поста нет картинок
    assert await service.max_similarity_to_confirmed(db_session, 1) is None  # сам с собой не сравнивается
    assert await service.confirmed_post_ids(db_session) == [1]

    # более раннее событие не перетирает позднее; отклонение после подтверждения снимает пост
    await service.record_case_decision(db_session, 10, 1, "dismissed", decided_at=t0 - timedelta(minutes=5))
    assert (await db_session.get(CaseDecision, 10)).status == "confirmed"
    await service.record_case_decision(db_session, 10, 1, "dismissed", decided_at=t0 + timedelta(minutes=5))
    await db_session.flush()
    db_session.expire_all()
    assert (await db_session.get(CaseDecision, 10)).status == "dismissed"
    assert await service.max_similarity_to_confirmed(db_session, 2) is None
    with pytest.raises(ValueError):
        await service.record_case_decision(db_session, 11, 1, "violation")


async def test_missing_blob_and_broken_image(db_session, fake_collector, img, blob_store, helpers) -> None:  # type: ignore[no-untyped-def]
    broken = await blob_store.put(helpers.make_png(999), "image/png")  # не зарегистрирована в fake → ValueError
    fake_collector.add_post(1, "syn_kino_tv", AD_TEXT, media=["f" * 64, broken, img["a_original"]])
    report = await service.index_post(db_session, 1)
    assert report.images_total == 3 and report.images_failed == 2 and report.images_indexed == 1
    assert report.text_indexed and await db_session.get(TextIndex, 1) is not None


async def test_clip_unavailable_text_still_indexed(db_session, fake_collector, img, fake_inference) -> None:  # type: ignore[no-untyped-def]
    fake_inference.clip_error = RuntimeError("open_clip не установлен")
    fake_collector.add_post(1, "syn_kino_tv", AD_TEXT, media=[img["a_original"]])
    report = await service.index_post(db_session, 1)
    assert report.images_failed == 1 and report.images_indexed == 0
    assert await _count(db_session, ImageIndex) == 0
    assert await db_session.get(TextIndex, 1) is not None


async def test_unknown_or_stub_post(db_session, fake_collector) -> None:  # type: ignore[no-untyped-def]
    assert (await service.index_post(db_session, 404)).found is False
    fake_collector.add_post(1, "syn_kino_tv", None, is_stub=True)
    assert (await service.index_post(db_session, 1)).found is False
    assert await _count(db_session, TextIndex) == 0


async def test_list_creative_groups(db_session, fake_collector, img) -> None:  # type: ignore[no-untyped-def]
    fake_collector.add_post(1, "syn_kino_tv", "a", media=[img["a_original"]])
    fake_collector.add_post(2, "syn_qiziqarli", "b", media=[img["a_crop"]])
    fake_collector.add_post(3, "syn_futbol_live", "c", media=[img["a_watermark"]])
    fake_collector.add_post(4, "syn_biznes_xabar", "d", media=[img["b_original"]])
    fake_collector.add_post(5, "syn_kripto_uz", "e", media=[img["b_crop"]])
    for pid in range(1, 6):
        await service.index_post(db_session, pid)
    groups = await service.list_creative_groups(db_session)
    assert [(g.size, g.channels_count, g.post_ids) for g in groups] == [(3, 3, [1, 2, 3]), (2, 2, [4, 5])]
    assert [g.size for g in await service.list_creative_groups(db_session, min_size=3)] == [3]


async def test_search_image_and_text(db_session, fake_collector, img, fake_inference, blob_store, helpers) -> None:  # type: ignore[no-untyped-def]
    fake_collector.add_post(1, "syn_kino_tv", AD_TEXT, media=[img["a_original"]])
    fake_collector.add_post(
        2, "syn_biznes_xabar", "Boshqa reklama matni bu yerda yozilgan uzunroq", media=[img["b_original"]]
    )
    await service.index_post(db_session, 1)
    await service.index_post(db_session, 2)

    query = fake_inference.register(
        helpers.make_png(555),
        helpers.FakeImage(helpers.flip_bits(helpers.random_bits(1), 10, 77), helpers.random_vector(1)),
    )
    found = await service.search_image(db_session, query)
    assert [(i.post_id, i.level) for i in found.items] == [(1, "same")]
    assert found.items[0].similarity >= 88 and found.models["clip"] == "fake-clip 1"
    everything = await service.search_image(db_session, query, min_similarity=0)
    assert [i.post_id for i in everything.items] == [1, 2]
    with pytest.raises(ValueError, match="изображением"):
        await service.search_image(db_session, b"not an image")
    with pytest.raises(ValueError, match="Пустой"):
        await service.search_image(db_session, b"")

    res = await service.search_text(db_session, AD_TEXT)
    assert res.items[0].post_id == 1 and res.items[0].same_text and res.items[0].jaccard >= 0.8
    short = await service.search_text(db_session, "КАЗИНО")  # кириллица → kazino, вхождение
    assert [(i.post_id, i.contains) for i in short.items] == [(1, True)]
    assert "kazino" in short.items[0].snippet
    assert (await service.search_text(db_session, "!!!")).items == []
    with pytest.raises(ValueError):
        await service.search_text(db_session, "   ")
