"""Наборы правил: publish (снимок правил + словарей, пороги, rules.published.v1), версионирование, сиды."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from sqlalchemy import select, text

from kuzatuv.core.events import RULES_PUBLISHED, OutboxEvent
from kuzatuv.knowledge import service
from kuzatuv.knowledge.seed import seed

CONTRACT = Path(__file__).resolve().parents[2] / "contracts" / "events" / "rules.published.v1.json"


async def _seeded(sessionmaker) -> dict:  # type: ignore[no-untyped-def]
    async with sessionmaker() as s:
        report = await seed(s)
        await s.commit()
    return report


# --------------------------------------------------------------------------- сиды


async def test_seed_loads_everything_and_publishes_v1(
    sessionmaker, client: httpx.AsyncClient, inspector_headers: dict
) -> None:  # type: ignore[no-untyped-def]
    report = await _seeded(sessionmaker)
    assert report["rules"] == 12 and report["dictionaries"] == 7 and report["rule_set_version"] == 1
    assert 5 <= report["legal_texts"] <= 20 and report["terms"] > 7 * 45

    async with sessionmaker() as s:
        rows = (await s.execute(text("SELECT feature, weight, status, legal_text_id FROM knowledge.rules"))).all()
        assert sorted((r.feature, r.weight) for r in rows) == sorted(
            [
                ("forbidden_topic", 40),
                ("blocked_domain", 40),
                ("similar_to_confirmed", 35),
                ("no_reklama_mark", 20),
                ("promise", 20),
                ("shared_promo_or_bot", 15),
                ("not_in_registry", 60),
                ("foreign_price", 15),
                ("zero_installment", 60),
                ("obfuscation", 15),
                ("credit_no_warning", 15),
                ("supplement_discount", 10),
            ]
        )
        assert all(r.status == "active" and r.legal_text_id is not None for r in rows)
        lex = (await s.execute(text("SELECT count(*) FROM knowledge.legal_texts WHERE url LIKE '%lex.uz%'"))).scalar()
        assert 5 <= lex <= 20

    r = await client.get("/v1/rule-sets/active", headers=inspector_headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["version"] == 1 and body["thresholds"] == {"yellow": 30, "red": 60}
    assert len(body["rules"]) == 12
    assert [g["title"] for g in body["org_groups"]] == ["Лицензия на проведение Умры"]
    assert set(body["dictionaries"]) == {
        "gambling",
        "promises",
        "credit",
        "credit_warning",
        "supplements",
        "discount",
        "reklama_mark",
    }
    gambling = body["dictionaries"]["gambling"]["terms"]
    assert {"term": "kazino", "lang": "uz_lat", "fuzzy": True, "norm": "kazino"} in gambling
    # норма кириллического термина — латиница (как в core.text.normalize)
    assert any(t["term"] == "казино" and t["norm"] == "kazino" for t in gambling)
    ft = next(x for x in body["rules"] if x["feature"] == "forbidden_topic")
    assert ft["weight"] == 40 and ft["legal_text"]["url"].startswith("https://lex.uz")

    # поиск по сид-цитатам
    hits = (await client.get("/v1/legal-texts/search", params={"q": "азартных игр"}, headers=inspector_headers)).json()
    assert hits and hits[0]["code"] == "zru776_st46" and "<b>" in hits[0]["headline"]


async def test_seed_is_idempotent(sessionmaker) -> None:  # type: ignore[no-untyped-def]
    await _seeded(sessionmaker)
    again = await _seeded(sessionmaker)
    assert again == {
        "legal_texts": 0,
        "dictionaries": 0,
        "terms": 0,
        "terms_removed": 0,
        "rules": 0,
        "org_groups": 0,
        "rule_set_version": 0,
    }
    async with sessionmaker() as s:
        assert (await s.execute(text("SELECT count(*) FROM knowledge.rule_sets"))).scalar() == 1
        assert (await s.execute(text("SELECT count(*) FROM knowledge.rules"))).scalar() == 12
        events = (await s.execute(select(OutboxEvent).where(OutboxEvent.type == RULES_PUBLISHED))).scalars().all()
        assert len(events) == 1


async def test_seed_removes_retired_tikish_from_loaded_db_and_republishes(sessionmaker) -> None:  # type: ignore[no-untyped-def]
    """БД, загруженная старым сидом (с одиночным «tikish/тикиш» в gambling): повторный сид удаляет термины
    и публикует новую версию набора с порогами действующего, чтобы classificator перестал их применять."""
    await _seeded(sessionmaker)
    async with sessionmaker() as s:
        gambling = await service.get_dictionary_by_code(s, "gambling")
        assert gambling is not None
        await service.add_terms(
            s, gambling.id, [{"term": "tikish", "lang": "uz_lat", "fuzzy": True}, {"term": "тикиш", "lang": "uz_cyr"}]
        )
        old = await service.publish_rule_set(s, published_by="admin", thresholds={"yellow": 35, "red": 65})
        assert {t.term for t in old.terms("gambling")} >= {"tikish", "тикиш"}
        await s.commit()

    report = await _seeded(sessionmaker)
    assert report["terms_removed"] == 2 and report["terms"] == 0
    assert report["rule_set_version"] == old.version + 1

    async with sessionmaker() as s:
        current = {t.term for t in await service.get_dictionary_terms(s, "gambling")}
        assert "tikish" not in current and "тикиш" not in current
        assert {"pul tikish", "пул тикиш", "tikib yuting"} <= current
        active = await service.get_active_rule_set(s)
        assert active is not None and active.version == old.version + 1
        assert not {"tikish", "тикиш"} & {t.term for t in active.terms("gambling")}
        assert active.thresholds.model_dump() == {"yellow": 35, "red": 65}  # пороги не сброшены на env
        # старая версия неизменна (воспроизводимость сигналов)
        prev = await service.get_rule_set(s, old.version)
        assert prev is not None and "tikish" in {t.term for t in prev.terms("gambling")}
        events = (await s.execute(select(OutboxEvent).where(OutboxEvent.type == RULES_PUBLISHED))).scalars().all()
        assert len(events) == 3

    # повторный запуск ничего не меняет и не публикует
    again = await _seeded(sessionmaker)
    assert again["terms_removed"] == 0 and again["rule_set_version"] == 0


async def test_seed_republishes_when_new_seed_terms_added(sessionmaker) -> None:  # type: ignore[no-untyped-def]
    """Сид добавил недостающие термины в уже опубликованную БД → новая версия набора с ними."""
    await _seeded(sessionmaker)
    async with sessionmaker() as s:
        gambling = await service.get_dictionary_by_code(s, "gambling")
        assert gambling is not None
        row = next(t for t in gambling.terms if t.term == "garov tikish")
        await service.delete_term(s, gambling.id, row.id)
        await service.publish_rule_set(s, published_by="admin")
        await s.commit()
    report = await _seeded(sessionmaker)
    assert report["terms"] == 1 and report["rule_set_version"] == 3
    async with sessionmaker() as s:
        active = await service.get_active_rule_set(s)
        assert active is not None and "garov tikish" in {t.term for t in active.terms("gambling")}


async def test_seed_runs_via_kuzatuv_seed(sessionmaker) -> None:  # type: ignore[no-untyped-def]
    from kuzatuv.seed import run_seeds

    done = await run_seeds(["knowledge"])
    assert done == ["knowledge"]
    async with sessionmaker() as s:
        assert await service.get_active_version(s) == 1


# --------------------------------------------------------------------------- publish


async def test_active_rule_set_404_before_publish(
    client: httpx.AsyncClient, inspector_headers: dict, db_session
) -> None:  # type: ignore[no-untyped-def]
    r = await client.get("/v1/rule-sets/active", headers=inspector_headers)
    assert r.status_code == 404 and "не опубликован" in r.json()["detail"]
    assert await service.get_active_rule_set(db_session) is None
    # без набора — пороги из env
    assert (await service.get_thresholds(db_session)).model_dump() == {"yellow": 30, "red": 60}


async def test_publish_only_admin(
    sessionmaker, client: httpx.AsyncClient, inspector_headers: dict, admin_headers: dict
) -> None:  # type: ignore[no-untyped-def]
    await _seeded(sessionmaker)
    assert (await client.post("/v1/rule-sets/publish", headers=inspector_headers)).status_code == 403
    r = await client.post("/v1/rule-sets/publish", headers=admin_headers)
    assert r.status_code == 201 and r.json()["version"] == 2 and r.json()["published_by"] == "admin"


async def test_publish_without_active_rules_conflict(client: httpx.AsyncClient, admin_headers: dict) -> None:
    r = await client.post("/v1/rule-sets/publish", headers=admin_headers)
    assert r.status_code == 409


async def test_publish_emits_event_in_same_transaction(sessionmaker) -> None:  # type: ignore[no-untyped-def]
    await _seeded(sessionmaker)
    # откат транзакции — нет ни набора, ни события
    async with sessionmaker() as s:
        await service.publish_rule_set(s, published_by="admin")
        await s.rollback()
    async with sessionmaker() as s:
        assert await service.get_active_version(s) == 1
        published = await service.publish_rule_set(s, published_by="admin", comment="  ")
        await s.commit()
        assert published.version == 2 and published.comment is None
    async with sessionmaker() as s:
        events = (
            (await s.execute(select(OutboxEvent).where(OutboxEvent.type == RULES_PUBLISHED).order_by(OutboxEvent.id)))
            .scalars()
            .all()
        )
        assert [e.subject for e in events] == ["rule_set/1", "rule_set/2"]
        data = events[-1].data
        assert data["version"] == 2 and data["rules_count"] == 12 and data["dictionaries_count"] == 7
        assert data["thresholds"] == {"yellow": 30, "red": 60}
        assert events[-1].source == "kuzatuv/knowledge"


async def test_event_matches_contract(sessionmaker) -> None:  # type: ignore[no-untyped-def]
    import json

    await _seeded(sessionmaker)
    schema = json.loads(CONTRACT.read_text(encoding="utf-8"))  # noqa: ASYNC240
    async with sessionmaker() as s:
        event = (await s.execute(select(OutboxEvent).where(OutboxEvent.type == RULES_PUBLISHED))).scalar_one()
    assert set(schema["required"]) <= set(event.data)
    assert set(event.data) <= set(schema["properties"])
    assert isinstance(event.data["version"], int)


async def test_thresholds_env_default_and_override(
    sessionmaker, monkeypatch: pytest.MonkeyPatch, client: httpx.AsyncClient, admin_headers: dict
) -> None:  # type: ignore[no-untyped-def]
    from kuzatuv.core.config import reset_settings_cache

    await _seeded(sessionmaker)
    monkeypatch.setenv("SCORE_YELLOW", "25")
    monkeypatch.setenv("SCORE_RED", "55")
    reset_settings_cache()
    try:
        r = await client.post("/v1/rule-sets/publish", headers=admin_headers)
        assert r.json()["thresholds"] == {"yellow": 25, "red": 55}
    finally:
        monkeypatch.delenv("SCORE_YELLOW")
        monkeypatch.delenv("SCORE_RED")
        reset_settings_cache()
    r = await client.post(
        "/v1/rule-sets/publish",
        json={"thresholds": {"yellow": 35, "red": 70}, "comment": "строже"},
        headers=admin_headers,
    )
    assert (
        r.status_code == 201 and r.json()["thresholds"] == {"yellow": 35, "red": 70} and r.json()["comment"] == "строже"
    )
    bad = await client.post(
        "/v1/rule-sets/publish", json={"thresholds": {"yellow": 70, "red": 60}}, headers=admin_headers
    )
    assert bad.status_code == 422
    async with sessionmaker() as s:
        assert (await service.get_thresholds(s)).model_dump() == {"yellow": 35, "red": 70}


async def test_snapshot_only_effective_active_rules(
    sessionmaker, client: httpx.AsyncClient, inspector_headers: dict, admin_headers: dict
) -> None:  # type: ignore[no-untyped-def]
    await _seeded(sessionmaker)
    legal = (await client.get("/v1/legal-texts", headers=inspector_headers)).json()[0]["id"]
    # черновик не попадает в снимок
    await client.post(
        "/v1/rules",
        json={"code": "draft_only", "title": "t", "feature": "promise", "weight": 5, "legal_text_id": legal},
        headers=inspector_headers,
    )
    # утверждённое правило с будущим valid_from — тоже нет
    future = (
        await client.post(
            "/v1/rules",
            json={
                "code": "future_rule",
                "title": "t",
                "feature": "promise",
                "weight": 5,
                "legal_text_id": legal,
                "valid_from": "2099-01-01T00:00:00Z",
            },
            headers=inspector_headers,
        )
    ).json()["id"]
    assert (await client.post(f"/v1/rules/{future}/approve", headers=admin_headers)).status_code == 200
    # выведенное — нет
    obf = (await client.get("/v1/rules", params={"code": "obfuscation"}, headers=inspector_headers)).json()[0]["id"]
    await client.patch(f"/v1/rules/{obf}", json={"status": "retired"}, headers=admin_headers)

    body = (await client.post("/v1/rule-sets/publish", headers=admin_headers)).json()
    codes = {r["code"] for r in body["rules"]}
    assert "draft_only" not in codes and "future_rule" not in codes and "obfuscation" not in codes
    assert len(codes) == 11


async def test_new_rule_set_differs_old_preserved(
    sessionmaker, client: httpx.AsyncClient, inspector_headers: dict, admin_headers: dict
) -> None:  # type: ignore[no-untyped-def]
    """Приёмка 7.3: новая версия снимка отличается, старая сохраняется неизменной (сигналы ссылаются на неё)."""
    await _seeded(sessionmaker)
    v1_before = (await client.get("/v1/rule-sets/1", headers=inspector_headers)).json()

    # юрист меняет вес forbidden_topic (новая версия правила) и добавляет термин в словарь
    ft = (await client.get("/v1/rules", params={"code": "forbidden_topic"}, headers=inspector_headers)).json()[0]
    new = (await client.patch(f"/v1/rules/{ft['id']}", json={"weight": 30}, headers=inspector_headers)).json()
    assert (await client.post(f"/v1/rules/{new['id']}/approve", headers=admin_headers)).status_code == 200
    gid = (await client.get("/v1/dictionaries", params={"code": "gambling"}, headers=inspector_headers)).json()[0]["id"]
    await client.post(
        f"/v1/dictionaries/{gid}/terms", json={"term": "vulkan kazino", "lang": "uz_lat"}, headers=inspector_headers
    )

    # до публикации действующий набор не меняется
    active = (await client.get("/v1/rule-sets/active", headers=inspector_headers)).json()
    assert active["version"] == 1

    v2 = (await client.post("/v1/rule-sets/publish", headers=admin_headers)).json()
    assert v2["version"] == 2
    w1 = {r["feature"]: r["weight"] for r in v1_before["rules"]}
    w2 = {r["feature"]: r["weight"] for r in v2["rules"]}
    assert w1["forbidden_topic"] == 40 and w2["forbidden_topic"] == 30
    assert any(t["term"] == "vulkan kazino" for t in v2["dictionaries"]["gambling"]["terms"])

    v1_after = (await client.get("/v1/rule-sets/1", headers=inspector_headers)).json()
    assert v1_after == v1_before  # старая версия не изменилась
    assert (await client.get("/v1/rule-sets/active", headers=inspector_headers)).json()["version"] == 2

    async with sessionmaker() as s:
        old = await service.get_rule_set(s, 1)
        cur = await service.get_active_rule_set(s)
        assert old is not None and cur is not None
        assert old.weights()["forbidden_topic"] == 40 and cur.weights()["forbidden_topic"] == 30
        assert cur["version"] == 2 and cur["thresholds"]["red"] == 60  # доступ как к dict
        assert cur.rule_for_feature("forbidden_topic").legal_text is not None  # type: ignore[union-attr]
        assert "kazino" in {t.norm for t in cur.terms("gambling")}

    listed = (await client.get("/v1/rule-sets", headers=inspector_headers)).json()
    assert [(x["version"], x["rules_count"], x["dictionaries_count"]) for x in listed] == [(2, 12, 7), (1, 12, 7)]
    assert (await client.get("/v1/rule-sets/99", headers=inspector_headers)).status_code == 404


async def test_rule_sets_rows_are_immutable_by_api(
    sessionmaker, client: httpx.AsyncClient, admin_headers: dict
) -> None:  # type: ignore[no-untyped-def]
    await _seeded(sessionmaker)
    for method in ("put", "patch", "delete"):
        r = await client.request(method, "/v1/rule-sets/1", headers=admin_headers)
        assert r.status_code == 405
