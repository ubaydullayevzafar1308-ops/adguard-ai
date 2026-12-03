"""API collector: ``GET/POST/PATCH /v1/channels``, ``GET /v1/posts?channel=&since=`` (раздел 7.1 ТЗ)."""

from __future__ import annotations

from datetime import UTC, datetime

from kuzatuv.collector import service

T0 = datetime(2026, 12, 2, 20, 0, tzinfo=UTC)


async def test_channels_require_token(client) -> None:  # type: ignore[no-untyped-def]
    assert (await client.get("/v1/channels")).status_code == 401
    assert (await client.post("/v1/channels", json={"username": "syn_x"})).status_code == 401
    assert (await client.patch("/v1/channels/1", json={"enabled": False})).status_code == 401
    assert (await client.get("/v1/posts")).status_code == 401


async def test_post_get_patch_channels(client, inspector_headers, admin_headers) -> None:  # type: ignore[no-untyped-def]
    r = await client.post(
        "/v1/channels", json={"username": "https://t.me/Syn_News", "title": "Syn"}, headers=inspector_headers
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["username"] == "syn_news" and body["priority"] == "hot" and body["source"] == "committee"
    assert body["enabled"] is True and body["created_at"] and body["last_polled_at"] is None

    again = await client.post("/v1/channels", json={"username": "@syn_news"}, headers=admin_headers)
    assert again.status_code == 200 and again.json()["id"] == body["id"]  # идемпотентно

    bad = await client.post("/v1/channels", json={"username": "x y"}, headers=inspector_headers)
    assert bad.status_code == 422 and "username" in bad.json()["detail"]
    bad_source = await client.post(
        "/v1/channels", json={"username": "syn_other", "source": "instagram"}, headers=inspector_headers
    )
    assert bad_source.status_code == 422

    await client.post(
        "/v1/channels", json={"username": "syn_cold", "priority": "cold", "source": "olx"}, headers=inspector_headers
    )
    lst = await client.get("/v1/channels", headers=inspector_headers)
    assert lst.status_code == 200 and [c["username"] for c in lst.json()] == ["syn_news", "syn_cold"]
    only_cold = await client.get("/v1/channels", params={"priority": "cold"}, headers=inspector_headers)
    assert [c["username"] for c in only_cold.json()] == ["syn_cold"]
    only_olx = await client.get("/v1/channels", params={"source": "olx"}, headers=inspector_headers)
    assert [c["username"] for c in only_olx.json()] == ["syn_cold"]

    p = await client.patch(
        f"/v1/channels/{body['id']}", json={"priority": "cold", "enabled": False}, headers=inspector_headers
    )
    assert p.status_code == 200 and p.json()["priority"] == "cold" and p.json()["enabled"] is False
    disabled = await client.get("/v1/channels", params={"enabled": "false"}, headers=inspector_headers)
    assert [c["username"] for c in disabled.json()] == ["syn_news"]

    p2 = await client.patch("/v1/channels", json={"username": "syn_cold", "priority": "hot"}, headers=inspector_headers)
    assert p2.status_code == 200 and p2.json()["priority"] == "hot"
    p3 = await client.patch("/v1/channels", json={"id": body["id"], "enabled": True}, headers=inspector_headers)
    assert p3.status_code == 200 and p3.json()["enabled"] is True
    assert (await client.patch("/v1/channels", json={"enabled": True}, headers=inspector_headers)).status_code == 422
    assert (
        await client.patch("/v1/channels/999999", json={"enabled": True}, headers=inspector_headers)
    ).status_code == 404
    assert (
        await client.patch(f"/v1/channels/{body['id']}", json={"priority": "warm"}, headers=inspector_headers)
    ).status_code == 422
    one = await client.get(f"/v1/channels/{body['id']}", headers=inspector_headers)
    assert one.status_code == 200 and one.json()["username"] == "syn_news"
    missing = await client.get("/v1/channels/999999", headers=inspector_headers)
    assert missing.status_code == 404 and missing.json()["detail"] == "Канал не найден"


async def test_posts_filters_channel_and_since(client, inspector_headers, sessionmaker, blob_store, make_page) -> None:  # type: ignore[no-untyped-def]
    async with sessionmaker() as s, s.begin():
        await service.ingest_page_html(s, "syn_news", make_page("syn_news", [1, 2, 3], step_minutes=60), T0)
        await service.ingest_page_html(s, "syn_other", make_page("syn_other", [7]), T0)

    all_posts = await client.get("/v1/posts", headers=inspector_headers)
    assert all_posts.status_code == 200 and len(all_posts.json()) == 4

    r = await client.get("/v1/posts", params={"channel": "syn_news"}, headers=inspector_headers)
    data = r.json()
    assert [p["message_id"] for p in data] == [3, 2, 1]
    post = data[0]
    for field in (
        "id", "channel_id", "username", "message_id", "permalink", "published_at", "edited_at", "text_raw",
        "text_html_sha256", "text_sha256", "views", "has_reklama_mark", "links", "mentions", "media",
        "first_seen_at", "last_seen_at", "deleted_from", "deleted_to", "gap_after_min",
    ):  # fmt: skip
        assert field in post
    assert post["permalink"] == "https://t.me/syn_news/3"

    since = await client.get(
        "/v1/posts", params={"channel": "@syn_news", "since": "2026-12-01T09:00:00Z"}, headers=inspector_headers
    )
    assert [p["message_id"] for p in since.json()] == [3, 2]
    by_since_only = await client.get(
        "/v1/posts", params={"since": "2026-12-01T09:30:00+00:00"}, headers=inspector_headers
    )
    assert [p["message_id"] for p in by_since_only.json()] == [3]
    bad = await client.get("/v1/posts", params={"since": "вчера"}, headers=inspector_headers)
    assert bad.status_code == 422

    one = await client.get(f"/v1/posts/{post['id']}", headers=inspector_headers)
    assert one.status_code == 200 and one.json()["message_id"] == 3
    assert (await client.get("/v1/posts/999999", headers=inspector_headers)).status_code == 404
    checks = await client.get(f"/v1/posts/{post['id']}/checks", headers=inspector_headers)
    assert checks.status_code == 200 and checks.json() == []


async def test_deleted_interval_visible_in_api(
    client, inspector_headers, sessionmaker, blob_store, make_page, make_embed
) -> None:  # type: ignore[no-untyped-def]
    async with sessionmaker() as s, s.begin():
        await service.ingest_page_html(s, "syn_news", make_page("syn_news", [10, 12]), T0)
        (gap,) = await service.find_gaps(s)
        await service.resolve_gap(s, gap, make_embed("syn_news", 11, status="not_found"), T0)
    r = await client.get("/v1/posts", params={"channel": "syn_news"}, headers=inspector_headers)
    stub = next(p for p in r.json() if p["message_id"] == 11)
    assert stub["is_stub"] is True and stub["deleted_from"] and stub["deleted_to"]
    no_stubs = await client.get(
        "/v1/posts", params={"channel": "syn_news", "include_stubs": "false"}, headers=inspector_headers
    )
    assert [p["message_id"] for p in no_stubs.json()] == [12, 10]
    checks = await client.get(f"/v1/posts/{stub['id']}/checks", headers=inspector_headers)
    assert [c["result"] for c in checks.json()] == ["deleted"]
