"""HTTP API smart_search: /v1/search/image (multipart), /v1/search/text, /v1/search/similar, /v1/creative-groups."""

from __future__ import annotations

import pytest

from kuzatuv.smart_search import service

AD_TEXT = (
    "Yangi kazino ochildi! Ro'yxatdan o'ting va 500 000 so'm bonus oling. Promokod LUCKY777, batafsil botda. "
    "Har kuni yutuqlar va keshbek"
)


@pytest.fixture
async def indexed(sessionmaker, fake_collector, fake_inference, blob_store, helpers):  # type: ignore[no-untyped-def]
    """Посты 1, 2 — одна кампания (креатив A), пост 3 — другой креатив. Возвращает байты картинки-запроса."""
    h = helpers
    bits, vec = h.random_bits(1), h.random_vector(1)
    a = await blob_store.put(fake_inference.register(h.make_png(1), h.FakeImage(bits, vec)), "image/png")
    a2 = await blob_store.put(
        fake_inference.register(
            h.make_png(2), h.FakeImage(h.flip_bits(bits, 8), h.blend(vec, h.random_vector(4), 0.1))
        ),
        "image/png",
    )
    other = await blob_store.put(
        fake_inference.register(h.make_png(3), h.FakeImage(h.random_bits(3), h.random_vector(3))), "image/png"
    )
    fake_collector.add_post(1, "syn_kino_tv", AD_TEXT, media=[a])
    fake_collector.add_post(2, "syn_futbol_live", "Boshqa matn", media=[a2])
    fake_collector.add_post(3, "syn_kitob", "Kitoblar haqida yangiliklar", media=[other])
    async with sessionmaker() as s, s.begin():
        for pid in (1, 2, 3):
            await service.index_post(s, pid)
    return fake_inference.register(h.make_png(77), h.FakeImage(h.flip_bits(bits, 5, 9), vec))


async def test_requires_token(client) -> None:  # type: ignore[no-untyped-def]
    assert (await client.get("/v1/search/text", params={"q": "kazino"})).status_code == 401
    assert (await client.get("/v1/creative-groups/1")).status_code == 401
    assert (await client.get("/v1/search/similar/1")).status_code == 401
    r = await client.post("/v1/search/image", files={"file": ("a.png", b"x", "image/png")})
    assert r.status_code == 401


async def test_search_image(client, inspector_headers, indexed) -> None:  # type: ignore[no-untyped-def]
    r = await client.post(
        "/v1/search/image", files={"file": ("q.png", indexed, "image/png")}, headers=inspector_headers
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert [(i["post_id"], i["level"]) for i in body["items"]] == [(1, "same"), (2, "same")]
    assert body["items"][0]["similarity"] >= 88 and body["items"][0]["group_id"] is not None
    assert body["items"][0]["level_label"] == "та же кампания"
    assert body["min_similarity"] == 72.0

    r = await client.post(
        "/v1/search/image",
        files={"file": ("q.png", indexed, "image/png")},
        params={"min_similarity": 0, "limit": 2},
        headers=inspector_headers,
    )
    assert [i["post_id"] for i in r.json()["items"]] == [1, 2]


async def test_search_image_validation(client, admin_headers, indexed) -> None:  # type: ignore[no-untyped-def]
    r = await client.post(
        "/v1/search/image", files={"file": ("a.png", b"not image", "image/png")}, headers=admin_headers
    )
    assert r.status_code == 422 and r.json()["detail"] == "Файл не является изображением"
    r = await client.post("/v1/search/image", files={"file": ("a.txt", b"hello", "text/plain")}, headers=admin_headers)
    assert r.status_code == 415
    big = b"\x89PNG" + b"0" * (service.MAX_IMAGE_BYTES + 10)
    r = await client.post("/v1/search/image", files={"file": ("a.png", big, "image/png")}, headers=admin_headers)
    assert r.status_code == 413
    r = await client.post("/v1/search/image", headers=admin_headers)
    assert r.status_code == 422


async def test_search_text(client, inspector_headers, indexed) -> None:  # type: ignore[no-untyped-def]
    r = await client.get("/v1/search/text", params={"q": AD_TEXT}, headers=inspector_headers)
    assert r.status_code == 200
    items = r.json()["items"]
    assert items[0]["post_id"] == 1 and items[0]["same_text"] is True and items[0]["jaccard"] >= 0.8
    r = await client.get("/v1/search/text", params={"q": "КАЗИНО ochildi"}, headers=inspector_headers)
    body = r.json()
    assert body["query_norm"] == "kazino ochildi"
    assert [(i["post_id"], i["contains"]) for i in body["items"]] == [(1, True)]
    assert (await client.get("/v1/search/text", params={"q": ""}, headers=inspector_headers)).status_code == 422
    assert (await client.get("/v1/search/text", params={"q": "   "}, headers=inspector_headers)).status_code == 422


async def test_similar_and_groups(client, inspector_headers, indexed) -> None:  # type: ignore[no-untyped-def]
    r = await client.get("/v1/search/similar/1", headers=inspector_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["group_id"] is not None
    assert [(i["post_id"], i["kind"], i["level"], i["username"]) for i in body["items"]] == [
        (2, "image", "same", "syn_futbol_live")
    ]
    group_id = body["group_id"]

    r = await client.get(f"/v1/creative-groups/{group_id}", headers=inspector_headers)
    assert r.status_code == 200
    group = r.json()
    assert group["id"] == group_id and group["size"] == 2 and group["channels_count"] == 2
    assert group["channels"] == ["syn_kino_tv", "syn_futbol_live"]
    assert {m["post_id"] for m in group["members"]} == {1, 2}
    assert all(m["similarity"] >= 88 for m in group["members"])

    r = await client.get("/v1/creative-groups", headers=inspector_headers)
    assert [g["id"] for g in r.json()] == [group_id]

    r = await client.get("/v1/creative-groups/9999", headers=inspector_headers)
    assert r.status_code == 404 and r.json()["detail"] == "Группа креативов не найдена"
    assert (await client.get("/v1/search/similar/3", headers=inspector_headers)).json()["items"] == []
