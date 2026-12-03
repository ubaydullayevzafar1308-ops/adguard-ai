"""HTTP API graph: /v1/clusters, /v1/clusters/{id}, /v1/domains, /v1/blocklist/export, /v1/requests."""

from __future__ import annotations

import csv
import io
import re

from openpyxl import load_workbook

from kuzatuv.core.events import AD_FLAGGED, publish
from kuzatuv.graph import service

PATHS = [
    "/v1/clusters",
    "/v1/clusters/1",
    "/v1/domains",
    "/v1/domains/x.example",
    "/v1/blocklist/export?format=csv",
    "/v1/requests",
    "/v1/graph/posts/1/evidence",
]


async def test_auth_required(client) -> None:  # type: ignore[no-untyped-def]
    for path in PATHS:
        resp = await client.get(path)
        assert resp.status_code == 401, path
        resp = await client.get(path, headers={"Authorization": "Bearer wrong"})
        assert resp.status_code == 401, path
    assert (await client.post("/v1/requests/1/send")).status_code == 401
    assert (await client.post("/v1/clusters/rebuild")).status_code == 401


async def _demo(db_session, sessionmaker, synth, run_outbox, graph_registry):  # type: ignore[no-untyped-def]
    await synth.load(db_session)
    await db_session.commit()
    await run_outbox(registry=graph_registry)
    from kuzatuv.collector import service as collector

    async with sessionmaker() as s:
        flagged = []
        for ch in ("syn_kino_tv", "syn_biznes_xabar", "syn_salomatlik"):
            posts = await collector.list_posts(s, channel=ch, limit=50)
            flagged.append(
                next(
                    p
                    for p in posts
                    if "promokod" in (p.text_raw or "").lower() or "промокод" in (p.text_raw or "").lower()
                )
            )
        for p in flagged:
            await publish(
                s, AD_FLAGGED, f"post/x/{p.id}", {"post_id": p.id, "signal_id": 1, "score": 95, "rule_set_version": 1}
            )
        await s.commit()
    await run_outbox(registry=graph_registry)


async def test_clusters_domains_export_api(
    client, inspector_headers, admin_headers, db_session, sessionmaker, synth, run_outbox, graph_registry, synthetic_web
) -> None:  # type: ignore[no-untyped-def]
    await _demo(db_session, sessionmaker, synth, run_outbox, graph_registry)
    h = inspector_headers

    resp = await client.get("/v1/clusters", headers=h)
    assert resp.status_code == 200
    clusters = resp.json()
    assert len(clusters) == 3
    assert all(c["confidence"] >= 0.9 for c in clusters)
    assert (await client.get("/v1/clusters?min_confidence=0.99", headers=h)).json() == []
    assert len((await client.get("/v1/clusters?min_confidence=0.9", headers=h)).json()) == 3
    assert (await client.get("/v1/clusters?min_confidence=2", headers=h)).status_code == 422

    cid = clusters[0]["id"]
    resp = await client.get(f"/v1/clusters/{cid}", headers=h)
    assert resp.status_code == 200
    detail = resp.json()
    for key in ("nodes", "shared_evidence", "confidence", "roles", "hypotheses", "pairs", "domains", "requests"):
        assert key in detail
    assert abs(sum(detail["hypotheses"].values()) - 1) < 1e-6
    # телефоны только маской / хешем
    body = resp.text
    assert not re.search(r"998[ -]?\(?\d{2}\)?[ -]?\d{3}[ -]?\d{2}[ -]?\d{2}", body.replace("***-**", ""))
    assert "+998 90 ***-**-" in body
    assert (await client.get("/v1/clusters/999999", headers=h)).status_code == 404

    resp = await client.get("/v1/domains?status=mirror", headers=h)
    assert [d["domain"] for d in resp.json()] == ["luckyspin-win.example"]
    assert resp.json()[0]["mirror_of"] == "luckyspin.example"
    resp = await client.get("/v1/domains?status=blocked_but_active", headers=h)
    assert [d["domain"] for d in resp.json()] == ["luckyspin.example"]
    assert (await client.get("/v1/domains?status=bogus", headers=h)).status_code == 422
    one = await client.get("/v1/domains/fastprofit.example", headers=h)
    assert one.status_code == 200 and one.json()["screenshot_sha256"]
    assert (await client.get("/v1/domains/nope.example", headers=h)).status_code == 404

    resp = await client.get("/v1/blocklist/export?format=csv", headers=h)
    assert resp.status_code == 200 and resp.headers["content-type"].startswith("text/csv")
    assert "attachment" in resp.headers["content-disposition"]
    rows = list(csv.DictReader(io.StringIO(resp.content.decode("utf-8-sig"))))
    assert {(r["domain"], r["status"]) for r in rows} == {
        ("luckyspin.example", "blocked_but_active"),
        ("luckyspin-win.example", "mirror"),
    }
    resp = await client.get("/v1/blocklist/export?format=xlsx", headers=h)
    assert resp.status_code == 200
    ws = load_workbook(io.BytesIO(resp.content)).active
    assert ws.cell(1, 1).value == "domain" and ws.max_row == 3
    resp = await client.get("/v1/blocklist/export?format=xlsx&status=new", headers=h)
    assert load_workbook(io.BytesIO(resp.content)).active.max_row > 3
    assert (await client.get("/v1/blocklist/export?format=pdf", headers=h)).status_code == 422

    # запросы: отправить может только inspector; домен-цель (зеркало) → requested
    reqs = (await client.get(f"/v1/requests?cluster_id={cid}", headers=h)).json()
    assert reqs and all(r["status"] == "draft" for r in reqs)
    all_reqs = (await client.get("/v1/requests", headers=h)).json()
    mirror_req = next(r for r in all_reqs if r["target"] == "luckyspin-win.example" and r["addressee"] == "registrar")
    # тексты черновиков (0 п. 5, 7.5 п. 10): без повторов, статус по-русски, хвост про зеркало — только у зеркал
    for r in all_reqs:
        txt = r["draft_text"]
        assert "домена домена" not in txt and "сайта сайта" not in txt and "заблокированного: —" not in txt
        assert "$" not in txt
        assert not re.search(r"Статус домена в системе: (new|mirror|requested|blocked|blocked_but_active)\b", txt)
    assert "Кому: Регистратор домена luckyspin-win.example" in mirror_req["draft_text"]
    assert "Статус домена в системе: зеркало заблокированного домена luckyspin.example" in mirror_req["draft_text"]
    other = next(r for r in all_reqs if r["addressee"] == "hosting" and r["target"] != "luckyspin-win.example")
    assert "зеркало" not in other["draft_text"] and "Кому: Хостинг-провайдер сайта " in other["draft_text"]
    assert (await client.post(f"/v1/requests/{mirror_req['id']}/send", headers=admin_headers)).status_code == 403
    resp = await client.post(f"/v1/requests/{mirror_req['id']}/send", headers=h)
    assert resp.status_code == 200 and resp.json()["status"] == "sent"
    assert (await client.post(f"/v1/requests/{mirror_req['id']}/send", headers=h)).status_code == 409
    assert (await client.post("/v1/requests/999999/send", headers=h)).status_code == 404
    dom = (await client.get("/v1/domains/luckyspin-win.example", headers=h)).json()
    assert dom["status"] == "requested" and dom["mirror_of"] == "luckyspin.example"

    # черновик в платёжную систему — вручную, только inspector
    url = f"/v1/clusters/{cid}/requests/payment"
    assert (await client.post(url, json={"target": "pay.example"}, headers=admin_headers)).status_code == 403
    resp = await client.post(url, json={"target": "https://Pay.example/checkout"}, headers=h)
    assert resp.status_code == 200, resp.text
    pay = resp.json()
    assert (pay["addressee"], pay["target"], pay["status"]) == ("payment", "pay.example", "draft")
    assert "Кому: Платёжная система" in pay["draft_text"] and "$" not in pay["draft_text"]
    assert (
        await client.post("/v1/clusters/999999/requests/payment", json={"target": "pay.example"}, headers=h)
    ).status_code == 404

    # улики поста
    async with sessionmaker() as s:
        cluster = await service.get_cluster(s, cid)
        pid = cluster.post_ids[0]
    ev = (await client.get(f"/v1/graph/posts/{pid}/evidence", headers=h)).json()
    assert ev["post_id"] == pid and ev["phone_masks"] and not any("000-00" in m for m in ev["phone_masks"])

    # пересчёт всех кластеров — только admin
    assert (await client.post("/v1/clusters/rebuild", headers=h)).status_code == 403
    resp = await client.post("/v1/clusters/rebuild", headers=admin_headers)
    assert resp.status_code == 200 and len(resp.json()) == 3
