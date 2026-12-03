"""Приёмка 7.6: дело из события (идемпотентно, priority), решение только inspector, ZIP с совпадающими хешами."""

from __future__ import annotations

import hashlib
import io
import json
import math
import zipfile

from sqlalchemy import text

from kuzatuv.core.events import AD_FLAGGED, CLUSTER_UPDATED, POST_DELETED, publish

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
HTML = b"<html><body><div class='tgme_widget_message_text'>Kazino bonus</div></body></html>"


async def _flag(session, post_id: int, signal_id: int, score: int = 95) -> None:  # type: ignore[no-untyped-def]
    await publish(
        session,
        AD_FLAGGED,
        f"post/syn_casino/{1000 + post_id}",
        {"post_id": post_id, "signal_id": signal_id, "score": score, "rule_set_version": 1},
    )


async def test_case_from_ad_flagged_idempotent(db_session, run_outbox, cases_registry, make_post, make_signal) -> None:  # type: ignore[no-untyped-def]
    from kuzatuv.cases import service

    make_post(1, views=1000)
    make_signal(10, 1, score=95)
    await _flag(db_session, 1, 10)
    await db_session.commit()
    await run_outbox(registry=cases_registry)

    queue = await service.list_queue(db_session)
    assert len(queue) == 1
    item = queue[0]
    assert item.post_id == 1 and item.case_status == "new" and item.signal_status == "red"
    assert item.priority == round(95 * math.log(1001), 4)
    assert item.channel == "syn_casino" and item.channel_title == "Казино Канал"
    assert [f.code for f in item.features] == ["forbidden_topic", "no_reklama_mark"]
    assert "+998 90 123-45-67" not in item.text_preview  # телефон в превью — маской

    # повторная доставка того же смысла и более старый сигнал не создают дублей и не откатывают дело
    await _flag(db_session, 1, 10)
    await db_session.commit()
    await run_outbox(registry=cases_registry)
    make_signal(5, 1, score=40, status="yellow")
    await service.upsert_from_signal(db_session, make_signal(5, 1, score=40, status="yellow"))
    queue = await service.list_queue(db_session)
    assert len(queue) == 1 and queue[0].signal_id == 10 and queue[0].score == 95

    # жёлтый сигнал (вызов classificator) создаёт дело; зелёный — нет
    make_post(2, views=0)
    assert (await service.upsert_from_signal(db_session, make_signal(20, 2, score=45, status="yellow"))).priority == 0
    make_post(3)
    assert await service.upsert_from_signal(db_session, make_signal(30, 3, score=5, status="green")) is None
    assert [q.post_id for q in await service.list_queue(db_session)] == [1, 2]
    assert [q.post_id for q in await service.list_queue(db_session, min_score=50)] == [1]

    # подозрение снято пересчётом — дело уходит из очереди, но не удаляется
    await service.upsert_from_signal(db_session, make_signal(40, 2, score=5, status="green"))
    assert [q.post_id for q in await service.list_queue(db_session)] == [1]
    assert [q.post_id for q in await service.list_queue(db_session, signal_status="green")] == [2]


async def test_cluster_and_deleted_events(db_session, run_outbox, cases_registry, make_post, make_signal) -> None:  # type: ignore[no-untyped-def]
    from kuzatuv.cases import service

    make_post(1)
    await service.upsert_from_signal(db_session, make_signal(10, 1))
    await publish(db_session, CLUSTER_UPDATED, "cluster/7", {"cluster_id": 7, "post_ids": [1, 99]})
    await publish(
        db_session,
        POST_DELETED,
        "post/syn_casino/1001",
        {"post_id": 1, "channel_id": 1, "username": "syn_casino", "message_id": 1001},
    )
    await db_session.commit()
    await run_outbox(registry=cases_registry)
    case = await service.get_case_by_post(db_session, 1)
    assert case.cluster_id == 7 and case.post_deleted_at is not None


async def test_decision_requires_inspector(
    db_session, client, inspector_headers, admin_headers, make_post, make_signal
) -> None:  # type: ignore[no-untyped-def]
    from kuzatuv.cases import service
    from kuzatuv.classificator.service import get_labels

    make_post(1)
    case = await service.upsert_from_signal(db_session, make_signal(10, 1))
    await db_session.commit()
    url = f"/v1/cases/{case.id}/decision"
    body = {"decision": "confirmed", "reason": "Реклама казино без пометки"}

    assert (await client.post(url, json=body)).status_code == 401
    assert (await client.post(url, json=body, headers=admin_headers)).status_code == 403
    assert (
        await client.post(url, json={"decision": "confirmed", "reason": "  "}, headers=inspector_headers)
    ).status_code == 422
    assert (await client.post("/v1/cases/999/decision", json=body, headers=inspector_headers)).status_code == 404

    r = await client.post(url, json=body, headers=inspector_headers)
    assert r.status_code == 200, r.text
    assert r.json()["case"]["status"] == "confirmed"

    labels = await get_labels(db_session, post_id=1)
    assert [(lb.label, lb.case_id, lb.by_user) for lb in labels] == [("violation", case.id, "inspector")]
    events = (
        await db_session.execute(
            text("SELECT type, data FROM core.outbox WHERE type LIKE 'case.%' ORDER BY created_at")
        )
    ).all()
    assert [e[0] for e in events] == ["case.confirmed.v1"]
    assert events[0][1]["case_id"] == case.id and events[0][1]["signal_id"] == 10

    card = (await client.get(f"/v1/cases/{case.id}", headers=inspector_headers)).json()
    assert card["decisions"][0]["decision"] == "confirmed"
    assert card["decisions"][0]["reason"] == "Реклама казино без пометки"


async def test_card_and_evidence_zip(
    sessionmaker, db_session, client, inspector_headers, blob_store, make_post, make_signal
) -> None:  # type: ignore[no-untyped-def]
    from kuzatuv.cases import service
    from kuzatuv.knowledge import service as knowledge
    from kuzatuv.knowledge.seed import seed as seed_knowledge

    async with sessionmaker() as s:
        await seed_knowledge(s)
        await s.commit()
    rule = (await knowledge.list_rules(db_session, feature="forbidden_topic", status="active"))[0]

    html_sha = await blob_store.put(HTML, "text/html")
    png_sha = await blob_store.put(PNG, "image/png")
    make_post(1, text_html_sha256=html_sha, media=[png_sha])
    feats = [{"code": "forbidden_topic", "weight": 40, "rule_id": rule.id, "fragment": "kazino", "source": "text"}]
    case = await service.upsert_from_signal(db_session, make_signal(10, 1, features=feats))
    await db_session.commit()

    card = (await client.get(f"/v1/cases/{case.id}", headers=inspector_headers)).json()
    f = card["signal"]["features"][0]
    assert (f["start"], f["end"]) == (0, 6) and f["title"] == rule.title and f["legal_text_id"] == rule.legal_text_id
    assert card["legal_texts"] and card["legal_texts"][0]["url"].startswith("http")
    assert card["post"]["url"] == "https://t.me/syn_casino/1001" and card["post"]["media"] == [png_sha]

    r = await client.get(f"/v1/cases/{case.id}/evidence.zip", headers=inspector_headers)
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    zf = zipfile.ZipFile(io.BytesIO(r.content))
    names = set(zf.namelist())
    assert {"act.json", "act.pdf", "source/post.html", "SHA256SUMS.txt"} <= names
    sums = dict(line.split("  ", 1)[::-1] for line in zf.read("SHA256SUMS.txt").decode().splitlines())
    assert set(sums) == names - {"SHA256SUMS.txt"}
    for name, sha in sums.items():
        assert hashlib.sha256(zf.read(name)).hexdigest() == sha, name
    act = json.loads(zf.read("act.json"))
    assert {x["sha256"] for x in act["files"]} == {html_sha, png_sha}
    assert act["legal_texts"][0]["text"] and act["signal"]["score"] == 95
    assert zf.read("act.pdf").startswith(b"%PDF")

    recorded = {e.sha256 for e in await service.list_evidence(db_session, case.id)}
    assert set(sums.values()) <= recorded
    packed = (
        await db_session.execute(text("SELECT data FROM core.outbox WHERE type = 'evidence.packed.v1'"))
    ).scalar_one()
    assert packed == {"case_id": case.id, "sha256": hashlib.sha256(r.content).hexdigest()}

    blob = await client.get(f"/v1/blobs/{png_sha}", headers=inspector_headers)
    assert blob.status_code == 200 and blob.headers["content-type"] == "image/png" and blob.content == PNG
    assert (await client.get(f"/v1/blobs/{'0' * 64}", headers=inspector_headers)).status_code == 404
    assert (await client.get(f"/v1/blobs/{png_sha}")).status_code == 401


def test_priority_with_unknown_views() -> None:
    from kuzatuv.cases import service

    # OLX не сообщает просмотры: дело не должно проваливаться в конец очереди; ноль просмотров — по-прежнему ноль
    assert service.compute_priority(40, None) == service.compute_priority(40, service.UNKNOWN_VIEWS) > 0
    assert service.compute_priority(40, 0) == 0


async def test_reported_channel_has_one_case_on_top(db_session, make_post, make_signal, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """О канале сообщил сотрудник: наверху одно, самое сильное дело, остальные — на обычных местах."""
    from kuzatuv.cases import service
    from kuzatuv.collector import service as col_service

    async def reported(session, channel_id):  # type: ignore[no-untyped-def]
        return {"id": channel_id, "title": "x", "source": "committee" if channel_id == 2 else "seed"}

    monkeypatch.setattr(col_service, "get_channel", reported)
    for pid, channel, score in ((1, 1, 100), (2, 2, 80), (3, 2, 95), (4, 2, 90)):
        make_post(pid, channel_id=channel, views=50)
        await service.upsert_from_signal(db_session, make_signal(pid * 10, pid, score=score))
    queue = await service.list_queue(db_session)
    assert [(q.post_id, q.reported) for q in queue] == [(3, True), (1, False), (4, True), (2, True)]
