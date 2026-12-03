"""classificator.service на БД: сигналы, пересчёт, ad.flagged, OCR с кэшем, метки, новые наборы правил."""

from __future__ import annotations

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from kuzatuv.classificator import service
from kuzatuv.classificator.models import Label, OcrCache, Signal
from kuzatuv.core.events import AD_FLAGGED, OutboxEvent
from kuzatuv.core.ports import OcrWord

KAZINO = "Yangi kazino ochildi! Ro'yxatdan o'ting va bonus oling: https://luckyspin.example/"


async def _flagged(session) -> list[OutboxEvent]:  # type: ignore[no-untyped-def]
    rows = await session.execute(select(OutboxEvent).where(OutboxEvent.type == AD_FLAGGED).order_by(OutboxEvent.id))
    return list(rows.scalars())


async def test_recompute_creates_signal_with_all_fields(db_session, rule_set, make_post, neighbors) -> None:  # type: ignore[no-untyped-def]
    make_post(1, KAZINO, links=["https://luckyspin.example/"])
    neighbors.similarity[1] = 92.0
    sig = await service.recompute(db_session, 1, reason="test")
    assert sig is not None
    assert (sig.post_id, sig.score, sig.status, sig.rule_set_version) == (1, 95, "red", rule_set)
    assert sig.recomputed_from is None and sig.reason == "test" and sig.created_at is not None
    assert {f.code for f in sig.features} == {"forbidden_topic", "similar_to_confirmed", "no_reklama_mark"}
    ft = sig.feature("forbidden_topic")
    assert ft is not None and ft.rule_id and ft.fragment == "kazino" and ft.source == "text" and ft.weight == 40
    assert "luckyspin.example" in sig.context["domains"]
    # соседи вызваны по согласованным именам
    called = {name for name, _ in neighbors.calls}
    assert {"is_blocked_or_mirror", "max_similarity_to_confirmed"} <= called

    row = await db_session.get(Signal, sig.id)
    assert isinstance(row.features, list) and row.features[0]["code"] == "forbidden_topic"


async def test_red_publishes_ad_flagged_once(db_session, rule_set, make_post, neighbors) -> None:  # type: ignore[no-untyped-def]
    make_post(7, KAZINO, links=["https://luckyspin.example/"], username="daryo", message_id=139781)
    neighbors.similarity[7] = 90
    sig = await service.recompute(db_session, 7)
    events = await _flagged(db_session)
    assert len(events) == 1
    ev = events[0]
    assert ev.subject == "post/daryo/139781" and ev.source == "kuzatuv/classificator"
    assert ev.data == {"post_id": 7, "signal_id": sig.id, "score": 95, "rule_set_version": rule_set}

    # повтор без изменений: тот же сигнал, нового ad.flagged нет (нет цикла graph → cluster.updated → …)
    again = await service.recompute(db_session, 7)
    assert again.id == sig.id
    assert len(await _flagged(db_session)) == 1
    assert (await db_session.execute(select(func.count()).select_from(Signal))).scalar() == 1


async def test_red_score_change_republishes(db_session, rule_set, make_post, neighbors) -> None:  # type: ignore[no-untyped-def]
    make_post(8, KAZINO, links=["https://luckyspin.example/"])
    neighbors.similarity[8] = 90
    first = await service.recompute(db_session, 8)
    neighbors.blocked.add("luckyspin.example")
    second = await service.recompute(db_session, 8)
    assert second.score == 100 and second.recomputed_from == first.id
    assert [e.data["signal_id"] for e in await _flagged(db_session)] == [first.id, second.id]


async def test_recompute_chain_keeps_old_signal(db_session, rule_set, make_post, neighbors) -> None:  # type: ignore[no-untyped-def]
    make_post(2, "Krossovkalar 350 000 so'm")
    first = await service.recompute(db_session, 2)
    assert (first.score, first.status) == (20, "green")
    make_post(2, "Krossovkalar 350 000 so'm. Onlayn kazino bonus!")  # пост отредактирован
    second = await service.recompute(db_session, 2, reason="post.edited.v1")
    assert second.id != first.id and second.recomputed_from == first.id and second.score == 60
    old = await service.get_signal(db_session, first.id)
    assert (old.score, old.status, old.rule_set_version) == (20, "green", rule_set)
    assert [s.id for s in await service.get_signal_history(db_session, 2)] == [second.id, first.id]
    assert (await service.get_latest_signal(db_session, 2)).id == second.id


async def test_yellow_goes_to_cases(db_session, rule_set, make_post, neighbors) -> None:  # type: ignore[no-untyped-def]
    make_post(3, "Onlayn kazino")
    sig = await service.recompute(db_session, 3)
    assert sig.status == "yellow"
    assert [s.id for s in neighbors.cases_calls] == [sig.id]
    assert await _flagged(db_session) == []
    await service.recompute(db_session, 3)  # без изменений — повторно не зовём
    assert len(neighbors.cases_calls) == 1
    queue = await service.list_signals(db_session, status=["yellow", "red"])
    assert [s.post_id for s in queue] == [3]


async def test_cleared_post_updates_its_case(db_session, rule_set, make_post, neighbors) -> None:  # type: ignore[no-untyped-def]
    make_post(3, "Onlayn kazino")
    await service.recompute(db_session, 3)
    make_post(3, "Bugun ob-havo yaxshi")  # пост исправлен: подозрения больше нет
    sig = await service.recompute(db_session, 3)
    assert sig.status == "green"
    assert [s.status for s in neighbors.cases_calls] == ["yellow", "green"]


async def test_missing_post_or_rule_set(db_session, neighbors, posts, make_post) -> None:  # type: ignore[no-untyped-def]
    assert await service.recompute(db_session, 404) is None
    make_post(5, "Onlayn kazino")
    assert await service.recompute(db_session, 5) is None  # набор правил ещё не опубликован
    assert (await db_session.execute(select(func.count()).select_from(Signal))).scalar() == 0


async def test_stub_post_is_skipped(db_session, rule_set, make_post) -> None:  # type: ignore[no-untyped-def]
    make_post(6, None, is_stub=True)
    assert await service.recompute(db_session, 6) is None


async def test_deleted_post_new_signal_with_flag(db_session, rule_set, make_post) -> None:  # type: ignore[no-untyped-def]
    from datetime import UTC, datetime

    make_post(9, "Onlayn kazino")
    first = await service.recompute(db_session, 9)
    make_post(
        9,
        "Onlayn kazino",
        deleted_from=datetime(2026, 12, 3, tzinfo=UTC),
        deleted_to=datetime(2026, 12, 3, 1, tzinfo=UTC),
    )
    second = await service.recompute(db_session, 9, reason="post.deleted.v1")
    assert second.id != first.id and second.context["post_deleted"] is True and second.score == first.score


async def test_ocr_feature_with_bbox_and_cache(db_session, rule_set, make_post, neighbors, blob_store) -> None:  # type: ignore[no-untyped-def]
    image = b"\x89PNG fake banner bytes"
    sha = await blob_store.put(image, "image/png")
    neighbors.ocr_words[image] = [
        OcrWord("KAZINO", 0.96, (40, 30, 260, 90)),
        OcrWord("BONUS", 0.95, (40, 100, 200, 150)),
    ]
    make_post(10, "Omadingizni sinab ko'ring!", media=[sha])
    sig = await service.recompute(db_session, 10)
    f = sig.feature("forbidden_topic")
    assert f is not None and f.source == "ocr" and f.bbox == [40, 30, 260, 90] and f.media_sha256 == sha
    assert sig.context["ocr"] == [{"media_sha256": sha, "words": 2, "model": "fake-ocr", "version": "test"}]
    cached = await db_session.get(OcrCache, sha)
    assert cached is not None and cached.words[0]["text"] == "KAZINO" and cached.model == "fake-ocr"

    neighbors.ocr_words.clear()
    await service.recompute(db_session, 10)
    assert neighbors.ocr_calls == 1  # второй расчёт взял OCR из кэша


async def test_ocr_missing_blob_is_skipped(db_session, rule_set, make_post, neighbors, blob_store) -> None:  # type: ignore[no-untyped-def]
    make_post(11, "Onlayn kazino", media=["f" * 64])
    sig = await service.recompute(db_session, 11)
    assert sig is not None and sig.context["ocr"] == []


async def test_shared_promo_uses_graph_counts(db_session, rule_set, make_post, neighbors) -> None:  # type: ignore[no-untyped-def]
    make_post(12, "promokod: LUCKY777 @syn_luckyspin_bot")
    neighbors.entity_channels[("promo", "LUCKY777")] = 3
    neighbors.entity_channels[("bot", "syn_luckyspin_bot")] = 2
    sig = await service.recompute(db_session, 12)
    f = sig.feature("shared_promo_or_bot")
    assert f is not None and f.details["entities"] == [{"type": "promo", "value": "LUCKY777", "channels": 3}]


async def test_blocked_domain_from_graph_evidence(db_session, rule_set, make_post, neighbors) -> None:  # type: ignore[no-untyped-def]
    # пост ведёт на go.example, конечный домен после редиректов (graph) — mirror.example
    make_post(13, "Bonus: https://go.example/r", links=["https://go.example/r"])
    neighbors.evidence[13] = {"domains": ["mirror.example"], "bots": [], "promos": []}
    neighbors.domain_statuses["mirror.example"] = "mirror"
    sig = await service.recompute(db_session, 13)
    f = sig.feature("blocked_domain")
    assert f is not None and f.fragment == "mirror.example" and f.weight == 40
    assert set(sig.context["domains"]) >= {"go.example", "mirror.example"}
    assert await service.posts_with_domain(db_session, "mirror.example") == [13]
    assert await service.posts_with_domain(db_session, "WWW.Mirror.Example") == [13]


async def test_new_rule_set_changes_new_scores_old_signals_keep_version(
    sessionmaker, rule_set, make_post, neighbors, run_outbox, classificator_registry
) -> None:  # type: ignore[no-untyped-def]
    """7.3-55/56: публикация нового набора меняет баллы новых постов, старые сигналы — со своей версией."""
    from kuzatuv.knowledge import service as knowledge

    make_post(20, "Onlayn kazino")
    async with sessionmaker() as s:
        old = await service.recompute(s, 20)
        await s.commit()
    assert (old.score, old.rule_set_version) == (40, 1)

    async with sessionmaker() as s:
        rule = (await knowledge.list_rules(s, status="active", feature="forbidden_topic"))[0]
        draft = await knowledge.update_rule(s, rule.id, {"weight": 30}, actor="inspector")
        await knowledge.approve_rule(s, draft.id, approved_by="admin")
        rs2 = await knowledge.publish_rule_set(s, "admin")
        await s.commit()
    assert rs2.version == 2

    await run_outbox(registry=classificator_registry)  # rules.published.v1 → пересчёт постов по v2

    make_post(21, "Onlayn kazino")
    async with sessionmaker() as s:
        new = await service.recompute(s, 21)
        await s.commit()
        assert (new.score, new.rule_set_version) == (30, 2)
        again_old = await service.get_signal(s, old.id)
        assert (again_old.score, again_old.rule_set_version) == (40, 1)  # старый сигнал не изменился
        latest20 = await service.get_latest_signal(s, 20)
        assert (latest20.score, latest20.rule_set_version, latest20.recomputed_from) == (30, 2, old.id)
        assert latest20.reason == "rules.published.v1"


async def test_rule_set_cache_by_version(db_session, rule_set) -> None:  # type: ignore[no-untyped-def]
    a = await service.load_rule_set(db_session)
    b = await service.load_rule_set(db_session)
    assert a is b and a.version == rule_set and len(a.rules) == 11
    service.clear_rule_set_cache()
    assert await service.load_rule_set(db_session) is not a


# --------------------------------------------------------------------------- метки


async def test_add_label(db_session, neighbors) -> None:  # type: ignore[no-untyped-def]
    a = await service.add_label(db_session, 5, "violation", "inspector", case_id=1, reason="казино")
    assert (a.post_id, a.label, a.by_user, a.case_id) == (5, "violation", "inspector", 1) and a.at is not None
    assert (await service.add_label(db_session, 5, "confirmed", "inspector", case_id=1)).id == a.id  # идемпотентно
    b = await service.add_label(db_session, 5, "dismissed", "inspector", case_id=1)
    assert b.label == "ok" and b.id != a.id
    assert (await service.latest_labels(db_session))[5].id == b.id
    assert [x.id for x in await service.get_labels(db_session, post_id=5)] == [b.id, a.id]
    with pytest.raises(ValueError):
        await service.add_label(db_session, 5, "нарушение", "inspector")
    with pytest.raises(ValueError):
        await service.add_label(db_session, 5, "ok", " ")


async def test_db_constraints(db_session, neighbors) -> None:  # type: ignore[no-untyped-def]
    """У сигнала нет статуса «нарушение» (ЗРУ-1115): только green/yellow/red; метка — violation/ok."""
    with pytest.raises(IntegrityError):
        await db_session.execute(
            text(
                "INSERT INTO classificator.signals (post_id, score, status, rule_set_version) "
                "VALUES (1, 10, 'violation', 1)"
            )
        )
    await db_session.rollback()
    with pytest.raises(IntegrityError):
        await db_session.execute(
            text(
                "INSERT INTO classificator.signals (post_id, score, status, rule_set_version) VALUES (1, 101, 'red', 1)"
            )
        )
    await db_session.rollback()
    with pytest.raises(IntegrityError):
        db_session.add(Label(post_id=1, label="maybe", by_user="x"))
        await db_session.flush()
    await db_session.rollback()


async def test_list_and_counts(db_session, rule_set, make_post, neighbors) -> None:  # type: ignore[no-untyped-def]
    make_post(30, "Onlayn kazino")  # 40 yellow
    make_post(31, "Bugun havo yaxshi")  # 0 green
    make_post(32, KAZINO, links=["https://luckyspin.example/"])  # 60 red
    await service.recompute_many(db_session, [30, 31, 32, 30])
    assert [s.post_id for s in await service.list_signals(db_session)] == [32, 30, 31]
    assert [s.post_id for s in await service.list_signals(db_session, status="red")] == [32]
    assert [s.post_id for s in await service.list_signals(db_session, min_score=40)] == [32, 30]
    assert await service.signal_counts(db_session) == {"green": 1, "yellow": 1, "red": 1, "total": 3}
    latest = await service.get_latest_signals(db_session, [30, 31, 99])
    assert set(latest) == {30, 31}
    with pytest.raises(ValueError):
        await service.list_signals(db_session, status="violation")


def test_neighbor_missing_module_or_function_returns_none() -> None:
    assert service.neighbor("nosuchmodule_xyz", "f") is None
    assert service.neighbor("knowledge", "no_such_function") is None
    assert service.neighbor("knowledge", "get_active_rule_set") is not None
