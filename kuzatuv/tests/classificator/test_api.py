"""HTTP API classificator: токен обязателен, роли, сигналы и метки."""

from __future__ import annotations

import httpx


async def _signal(sessionmaker, post_id: int):  # type: ignore[no-untyped-def]
    from kuzatuv.classificator import service

    async with sessionmaker() as s:
        sig = await service.recompute(s, post_id)
        await s.commit()
    return sig


async def test_signal_endpoints(
    client: httpx.AsyncClient, sessionmaker, rule_set, make_post, inspector_headers, admin_headers
) -> None:  # type: ignore[no-untyped-def]
    make_post(1, "Onlayn kazino: https://luckyspin.example/", links=["https://luckyspin.example/"])
    sig = await _signal(sessionmaker, 1)

    assert (await client.get("/v1/signals/1")).status_code == 401
    r = await client.get("/v1/signals/1", headers=inspector_headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["id"] == sig.id and body["score"] == 60 and body["status"] == "red" and body["rule_set_version"] == 1
    f = body["features"][0]
    assert {"code", "weight", "rule_id", "fragment", "source"} <= set(f)

    r = await client.get("/v1/signals/999", headers=inspector_headers)
    assert r.status_code == 404 and r.json()["detail"] == "Сигнал для поста не найден"

    r = await client.get(f"/v1/signals/by-id/{sig.id}", headers=inspector_headers)
    assert r.status_code == 200 and r.json()["post_id"] == 1
    assert (await client.get("/v1/signals/by-id/999", headers=inspector_headers)).status_code == 404

    r = await client.get("/v1/signals/1/history", headers=inspector_headers)
    assert [x["id"] for x in r.json()] == [sig.id]

    r = await client.get("/v1/signals", params={"status": "red", "min_score": 50}, headers=inspector_headers)
    assert [x["post_id"] for x in r.json()] == [1]
    assert (
        await client.get("/v1/signals", params={"status": "violation"}, headers=inspector_headers)
    ).status_code == 422

    r = await client.get("/v1/signals/stats", headers=inspector_headers)
    assert r.json() == {"green": 0, "yellow": 0, "red": 1, "total": 1}

    # пересчёт — только admin
    assert (await client.post("/v1/signals/1/recompute", headers=inspector_headers)).status_code == 403
    r = await client.post("/v1/signals/1/recompute", headers=admin_headers)
    assert r.status_code == 200 and r.json()["id"] == sig.id  # ничего не изменилось — тот же сигнал
    assert (await client.post("/v1/signals/404/recompute", headers=admin_headers)).status_code == 404


async def test_label_endpoints(client: httpx.AsyncClient, neighbors, inspector_headers, admin_headers) -> None:  # type: ignore[no-untyped-def]
    payload = {"post_id": 5, "label": "violation", "reason": "казино", "case_id": 3}
    assert (await client.post("/v1/labels", json=payload)).status_code == 401
    assert (await client.post("/v1/labels", json=payload, headers=admin_headers)).status_code == 403
    r = await client.post("/v1/labels", json=payload, headers=inspector_headers)
    assert r.status_code == 201, r.text
    assert r.json()["label"] == "violation" and r.json()["by_user"]
    bad = await client.post("/v1/labels", json={"post_id": 5, "label": "spam"}, headers=inspector_headers)
    assert bad.status_code == 422
    r = await client.get("/v1/labels", params={"post_id": 5}, headers=inspector_headers)
    assert len(r.json()) == 1
