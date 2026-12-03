"""API правил: CRUD, статусы draft/review/active/retired, approve другим пользователем (admin), версии."""

from __future__ import annotations

import httpx
from sqlalchemy import text


async def _legal_id(client: httpx.AsyncClient, headers: dict) -> int:
    r = await client.post(
        "/v1/legal-texts",
        json={
            "law": "ЗРУ-776",
            "article": "Статья 46",
            "text": "Не допускается реклама азартных игр.",
            "url": "https://lex.uz/docs/6052633",
        },
        headers=headers,
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _rule(legal_id: int | None = None, **kw: object) -> dict:
    body: dict = {
        "code": "forbidden_topic",
        "title": "Азартные игры",
        "feature": "forbidden_topic",
        "weight": 40,
        "params": {"dictionaries": ["gambling"], "fuzzy_threshold": 90},
        "legal_text_id": legal_id,
    }
    body.update(kw)
    return body


async def test_rules_require_token(client: httpx.AsyncClient) -> None:
    assert (await client.get("/v1/rules")).status_code == 401
    assert (await client.post("/v1/rules", json=_rule())).status_code == 401
    assert (await client.post("/v1/rules/1/approve")).status_code == 401
    assert (await client.post("/v1/rule-sets/publish")).status_code == 401


async def test_create_rule_is_draft_and_audited(client: httpx.AsyncClient, inspector_headers: dict) -> None:
    lid = await _legal_id(client, inspector_headers)
    r = await client.post("/v1/rules", json=_rule(lid), headers=inspector_headers)
    assert r.status_code == 201, r.text
    rule = r.json()
    assert rule["status"] == "draft" and rule["version"] == 1
    assert rule["created_by"] == "inspector" and rule["approved_by"] is None
    assert rule["legal_text"]["id"] == lid and rule["legal_text"]["url"].startswith("https://lex.uz")
    assert rule["params"] == {"dictionaries": ["gambling"], "fuzzy_threshold": 90}


async def test_cannot_create_or_patch_directly_active(
    client: httpx.AsyncClient, inspector_headers: dict, admin_headers: dict
) -> None:
    lid = await _legal_id(client, inspector_headers)
    for headers in (inspector_headers, admin_headers):
        r = await client.post("/v1/rules", json=_rule(lid, status="active"), headers=headers)
        assert r.status_code == 422 and "approve" in r.text
    rid = (await client.post("/v1/rules", json=_rule(lid), headers=inspector_headers)).json()["id"]
    for headers in (inspector_headers, admin_headers):
        r = await client.patch(f"/v1/rules/{rid}", json={"status": "active"}, headers=headers)
        assert r.status_code == 422
    assert (await client.get(f"/v1/rules/{rid}", headers=inspector_headers)).json()["status"] == "draft"


async def test_rule_validation(client: httpx.AsyncClient, inspector_headers: dict) -> None:
    assert (await client.post("/v1/rules", json=_rule(feature="unknown"), headers=inspector_headers)).status_code == 422
    assert (await client.post("/v1/rules", json=_rule(weight=101), headers=inspector_headers)).status_code == 422
    assert (await client.post("/v1/rules", json=_rule(weight=-1), headers=inspector_headers)).status_code == 422
    r = await client.post("/v1/rules", json=_rule(legal_text_id=999), headers=inspector_headers)
    assert r.status_code == 422 and "999" in r.text
    r = await client.post(
        "/v1/rules",
        json=_rule(valid_from="2026-12-10T00:00:00Z", valid_to="2026-12-01T00:00:00Z"),
        headers=inspector_headers,
    )
    assert r.status_code == 422


async def test_approve_only_admin_and_other_user(
    client: httpx.AsyncClient, inspector_headers: dict, admin_headers: dict
) -> None:
    lid = await _legal_id(client, inspector_headers)
    rid = (await client.post("/v1/rules", json=_rule(lid), headers=inspector_headers)).json()["id"]

    # inspector не утверждает
    assert (await client.post(f"/v1/rules/{rid}/approve", headers=inspector_headers)).status_code == 403

    # admin не утверждает своё правило
    own = (await client.post("/v1/rules", json=_rule(lid, code="own_rule"), headers=admin_headers)).json()["id"]
    r = await client.post(f"/v1/rules/{own}/approve", headers=admin_headers)
    assert r.status_code == 403 and "другой пользователь" in r.json()["detail"]

    r = await client.post(f"/v1/rules/{rid}/approve", headers=admin_headers)
    assert r.status_code == 200, r.text
    rule = r.json()
    assert rule["status"] == "active" and rule["approved_by"] == "admin" and rule["created_by"] == "inspector"
    assert rule["approved_at"] and rule["valid_from"]
    # повторно — конфликт
    assert (await client.post(f"/v1/rules/{rid}/approve", headers=admin_headers)).status_code == 409
    assert (await client.post("/v1/rules/999999/approve", headers=admin_headers)).status_code == 404


async def test_approve_requires_legal_text(
    client: httpx.AsyncClient, inspector_headers: dict, admin_headers: dict
) -> None:
    rid = (await client.post("/v1/rules", json=_rule(None), headers=inspector_headers)).json()["id"]
    r = await client.post(f"/v1/rules/{rid}/approve", headers=admin_headers)
    assert r.status_code == 422 and "статью закона" in r.json()["detail"]


async def test_db_constraints_guard_lifecycle(db_session) -> None:  # type: ignore[no-untyped-def]
    import sqlalchemy.exc

    cols = "INSERT INTO knowledge.rules (code, title, feature, weight, status, created_by, approved_by) VALUES "
    bad = [
        cols + "('a', 't', 'promise', 1, 'active', 'u', NULL)",  # active без approved_by
        cols + "('b', 't', 'promise', 1, 'draft', 'u', 'u')",  # approved_by = created_by
        cols + "('c', 't', 'promise', 1, 'bogus', 'u', NULL)",  # неизвестный статус
        cols + "('d', 't', 'promise', 101, 'draft', 'u', NULL)",  # вес вне 0..100
    ]
    for sql in bad:
        try:
            async with db_session.begin_nested():
                await db_session.execute(text(sql))
        except sqlalchemy.exc.IntegrityError:
            continue
        raise AssertionError(f"ограничение не сработало: {sql}")


async def test_draft_review_patch_and_delete(
    client: httpx.AsyncClient, inspector_headers: dict, admin_headers: dict
) -> None:
    lid = await _legal_id(client, inspector_headers)
    rid = (await client.post("/v1/rules", json=_rule(lid), headers=inspector_headers)).json()["id"]
    r = await client.patch(f"/v1/rules/{rid}", json={"weight": 35, "status": "review"}, headers=inspector_headers)
    assert r.status_code == 200 and r.json()["weight"] == 35 and r.json()["status"] == "review"
    assert r.json()["id"] == rid and r.json()["version"] == 1  # черновик правится на месте
    r = await client.patch(f"/v1/rules/{rid}", json={"title": None}, headers=inspector_headers)
    assert r.status_code == 422

    listed = (await client.get("/v1/rules", params={"status": "review"}, headers=inspector_headers)).json()
    assert [x["id"] for x in listed] == [rid]
    assert (await client.get("/v1/rules", params={"status": "bad"}, headers=inspector_headers)).status_code == 422
    assert (await client.get("/v1/rules", params={"feature": "promise"}, headers=inspector_headers)).json() == []

    # review → approve работает
    assert (await client.post(f"/v1/rules/{rid}/approve", headers=admin_headers)).json()["status"] == "active"

    draft = (await client.post("/v1/rules", json=_rule(lid, code="tmp"), headers=inspector_headers)).json()["id"]
    assert (await client.delete(f"/v1/rules/{draft}", headers=inspector_headers)).status_code == 204
    assert (await client.get(f"/v1/rules/{draft}", headers=inspector_headers)).status_code == 404


async def test_retire_active_only_admin(
    client: httpx.AsyncClient, inspector_headers: dict, admin_headers: dict
) -> None:
    lid = await _legal_id(client, inspector_headers)
    rid = (await client.post("/v1/rules", json=_rule(lid), headers=inspector_headers)).json()["id"]
    await client.post(f"/v1/rules/{rid}/approve", headers=admin_headers)

    assert (await client.delete(f"/v1/rules/{rid}", headers=inspector_headers)).status_code == 403
    assert (
        await client.patch(f"/v1/rules/{rid}", json={"status": "retired"}, headers=inspector_headers)
    ).status_code == 403

    r = await client.patch(f"/v1/rules/{rid}", json={"status": "retired"}, headers=admin_headers)
    assert r.status_code == 200 and r.json()["status"] == "retired" and r.json()["valid_to"]
    # история не удаляется
    assert (await client.delete(f"/v1/rules/{rid}", headers=admin_headers)).status_code == 409
    assert (await client.get(f"/v1/rules/{rid}", headers=inspector_headers)).json()["status"] == "retired"


async def test_delete_active_retires(client: httpx.AsyncClient, inspector_headers: dict, admin_headers: dict) -> None:
    lid = await _legal_id(client, inspector_headers)
    rid = (await client.post("/v1/rules", json=_rule(lid), headers=inspector_headers)).json()["id"]
    await client.post(f"/v1/rules/{rid}/approve", headers=admin_headers)
    r = await client.delete(f"/v1/rules/{rid}", headers=admin_headers)
    assert r.status_code == 200 and r.json()["status"] == "retired"


async def test_editing_active_rule_creates_new_version(
    client: httpx.AsyncClient, inspector_headers: dict, admin_headers: dict
) -> None:
    lid = await _legal_id(client, inspector_headers)
    v1 = (await client.post("/v1/rules", json=_rule(lid), headers=inspector_headers)).json()
    await client.post(f"/v1/rules/{v1['id']}/approve", headers=admin_headers)

    r = await client.patch(f"/v1/rules/{v1['id']}", json={"weight": 30}, headers=inspector_headers)
    assert r.status_code == 200, r.text
    v2 = r.json()
    assert v2["id"] != v1["id"] and v2["code"] == v1["code"] and v2["version"] == 2
    assert v2["status"] == "draft" and v2["weight"] == 30 and v2["legal_text_id"] == lid
    assert v2["created_by"] == "inspector" and v2["approved_by"] is None
    # действующая версия не изменилась
    cur = (await client.get(f"/v1/rules/{v1['id']}", headers=inspector_headers)).json()
    assert cur["status"] == "active" and cur["weight"] == 40

    # утверждение v2 выводит v1 из действия
    assert (await client.post(f"/v1/rules/{v2['id']}/approve", headers=admin_headers)).json()["status"] == "active"
    old = (await client.get(f"/v1/rules/{v1['id']}", headers=inspector_headers)).json()
    assert old["status"] == "retired" and old["valid_to"]
    versions = (await client.get("/v1/rules", params={"code": "forbidden_topic"}, headers=inspector_headers)).json()
    assert [(x["version"], x["status"]) for x in versions] == [(1, "retired"), (2, "active")]

    # POST с существующим code — следующая версия
    r = await client.post("/v1/rules", json=_rule(lid, weight=25), headers=inspector_headers)
    assert r.json()["version"] == 3 and r.json()["status"] == "draft"

    # retired + изменение — тоже новая версия
    r = await client.patch(f"/v1/rules/{v1['id']}", json={"weight": 10}, headers=inspector_headers)
    assert r.json()["version"] == 4 and r.json()["status"] == "draft"


async def test_service_create_draft_rule_for_recalibrate(
    client: httpx.AsyncClient, inspector_headers: dict, admin_headers: dict, db_session
) -> None:  # type: ignore[no-untyped-def]
    from kuzatuv.knowledge import service

    lid = await _legal_id(client, inspector_headers)
    rid = (await client.post("/v1/rules", json=_rule(lid), headers=inspector_headers)).json()["id"]
    await client.post(f"/v1/rules/{rid}/approve", headers=admin_headers)

    draft = await service.create_draft_rule(db_session, code="forbidden_topic", weight=33, created_by="recalibrate")
    assert draft.status == "draft" and draft.version == 2 and draft.weight == 33
    assert draft.feature == "forbidden_topic" and draft.legal_text_id == lid
    active = await service.list_rules(db_session, status="active")
    assert [(r.id, r.weight) for r in active] == [(rid, 40)]  # активные не тронуты

    found = await service.get_legal_text_for_rule(db_session, rid)
    assert found is not None and found.id == lid
    assert (await service.get_legal_texts_for_rules(db_session, [rid, draft.id]))[rid].id == lid
    assert [r.id for r in await service.get_rules(db_session, [draft.id, rid])] == [draft.id, rid]
    assert await service.get_rule(db_session, 10**9) is None
