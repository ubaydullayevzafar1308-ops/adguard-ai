"""Группы проверенных организаций: создание, правка, попадание в набор правил."""

from __future__ import annotations

from .test_rule_sets import _seeded

BODY = {"title": "Лицензия на займы", "topics": ["mikroqarz"], "members": [{"name": "Test Finans", "city": "Ташкент"}]}


async def test_group_applies_after_publish(sessionmaker, client, inspector_headers, admin_headers) -> None:
    await _seeded(sessionmaker)
    groups = (await client.get("/v1/org-groups", headers=inspector_headers)).json()
    umra = groups[0]
    assert umra["title"] == "Лицензия на проведение Умры" and len(umra["members"]) == 14 and umra["applied"]

    created = await client.post("/v1/org-groups", json=BODY, headers=inspector_headers)
    assert created.status_code == 201 and created.json()["applied"] is False
    assert (await client.post("/v1/org-groups", json=BODY, headers=inspector_headers)).status_code == 409
    assert (await client.post("/v1/rule-sets/publish", json={}, headers=inspector_headers)).status_code == 403
    assert (await client.post("/v1/rule-sets/publish", json={}, headers=admin_headers)).status_code == 201
    gid = created.json()["id"]
    now = {g["id"]: g for g in (await client.get("/v1/org-groups", headers=inspector_headers)).json()}
    assert now[gid]["applied"] is True

    moved = BODY | {"members": [{"name": "Test Finans", "city": "Ташкент", "address": "ул. Новая, 1"}]}
    same = (await client.put(f"/v1/org-groups/{gid}", json=moved, headers=inspector_headers)).json()
    assert same["applied"] is True and same["members"][0]["address"] == "ул. Новая, 1"

    changed = await client.put(
        f"/v1/org-groups/{gid}", json=BODY | {"members": [{"name": "Other Finans"}]}, headers=inspector_headers
    )
    assert changed.status_code == 200 and changed.json()["applied"] is False
    assert (await client.delete(f"/v1/org-groups/{gid}", headers=inspector_headers)).status_code == 204
    bad = BODY | {"topics": ["a"]}
    assert (await client.post("/v1/org-groups", json=bad, headers=inspector_headers)).status_code == 422
