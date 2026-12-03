"""API knowledge: цитаты законов (CRUD, поиск tsvector + ts_headline) и словари с терминами."""

from __future__ import annotations

import httpx
from sqlalchemy import text

LEX = "https://lex.uz/ru/docs/6052633"


def _legal(**kw: object) -> dict:
    body = {
        "law": "ЗРУ-776 «О рекламе»",
        "article": "Статья 46",
        "part": "часть первая",
        "text": "Не допускается реклама азартных и других основанных на риске игр.",
        "url": LEX,
        "edition_date": "2022-06-07",
    }
    body.update(kw)
    return body


# --------------------------------------------------------------------------- legal texts


async def test_legal_texts_require_token(client: httpx.AsyncClient) -> None:
    assert (await client.get("/v1/legal-texts")).status_code == 401
    assert (await client.post("/v1/legal-texts", json=_legal())).status_code == 401
    assert (await client.get("/v1/legal-texts/search", params={"q": "реклама"})).status_code == 401


async def test_legal_text_crud(client: httpx.AsyncClient, inspector_headers: dict) -> None:
    r = await client.post("/v1/legal-texts", json=_legal(code="zru776_st46"), headers=inspector_headers)
    assert r.status_code == 201, r.text
    created = r.json()
    assert created["url"] == LEX and created["edition_date"] == "2022-06-07" and created["verified"] is False
    lid = created["id"]

    assert (await client.get(f"/v1/legal-texts/{lid}", headers=inspector_headers)).json()["code"] == "zru776_st46"
    listed = (await client.get("/v1/legal-texts", params={"law": "776"}, headers=inspector_headers)).json()
    assert [x["id"] for x in listed] == [lid]

    r = await client.patch(
        f"/v1/legal-texts/{lid}", json={"part": "часть вторая", "verified": True}, headers=inspector_headers
    )
    assert r.status_code == 200 and r.json()["part"] == "часть вторая" and r.json()["verified"] is True

    # дубль кода
    r = await client.post("/v1/legal-texts", json=_legal(code="zru776_st46"), headers=inspector_headers)
    assert r.status_code == 409

    assert (await client.delete(f"/v1/legal-texts/{lid}", headers=inspector_headers)).status_code == 204
    assert (await client.get(f"/v1/legal-texts/{lid}", headers=inspector_headers)).status_code == 404


async def test_legal_text_source_is_any_site_or_file(client: httpx.AsyncClient, inspector_headers: dict) -> None:
    for url in ("https://gov.uz/page", "", "https://www.lex.uz/docs/1"):
        r = await client.post("/v1/legal-texts", json=_legal(url=url), headers=inspector_headers)
        assert r.status_code == 201 and r.json()["url"] == url
    r = await client.post("/v1/legal-texts", json=_legal(url="javascript:alert(1)"), headers=inspector_headers)
    assert r.status_code == 422
    r = await client.post("/v1/legal-texts", json=_legal(text="  "), headers=inspector_headers)
    assert r.status_code == 422


async def test_tsv_generated_and_gin_index(client: httpx.AsyncClient, inspector_headers: dict, db_session) -> None:  # type: ignore[no-untyped-def]
    await client.post("/v1/legal-texts", json=_legal(), headers=inspector_headers)
    tsv = (await db_session.execute(text("SELECT tsv::text FROM knowledge.legal_texts"))).scalar_one()
    assert "'азартных'" in tsv and "'46'" in tsv  # text + article
    idx = (
        await db_session.execute(
            text("SELECT indexdef FROM pg_indexes WHERE schemaname='knowledge' AND indexname='ix_legal_texts_tsv'")
        )
    ).scalar_one()
    assert "gin" in idx.lower()


async def test_search_websearch_and_headline(client: httpx.AsyncClient, inspector_headers: dict) -> None:
    await client.post("/v1/legal-texts", json=_legal(), headers=inspector_headers)
    await client.post(
        "/v1/legal-texts",
        json=_legal(article="Статья 18", text="Реклама должна быть отделена от другой информации."),
        headers=inspector_headers,
    )
    r = await client.get("/v1/legal-texts/search", params={"q": "азартных игр"}, headers=inspector_headers)
    assert r.status_code == 200, r.text
    hits = r.json()
    assert len(hits) == 1 and hits[0]["article"] == "Статья 46"
    assert "<b>азартных</b>" in hits[0]["headline"] and hits[0]["rank"] > 0
    assert hits[0]["url"] == LEX

    # синтаксис websearch: OR и исключение
    r = await client.get("/v1/legal-texts/search", params={"q": "азартных or отделена"}, headers=inspector_headers)
    assert len(r.json()) == 2
    r = await client.get("/v1/legal-texts/search", params={"q": "реклама -азартных"}, headers=inspector_headers)
    assert [h["article"] for h in r.json()] == ["Статья 18"]
    r = await client.get("/v1/legal-texts/search", params={"q": '"другой информации"'}, headers=inspector_headers)
    assert [h["article"] for h in r.json()] == ["Статья 18"]

    # без стемминга в 'simple' — префиксный повтор находит другую форму слова
    r = await client.get("/v1/legal-texts/search", params={"q": "рекламы"}, headers=inspector_headers)
    assert len(r.json()) == 2
    r = await client.get("/v1/legal-texts/search", params={"q": "несуществующееслово"}, headers=inspector_headers)
    assert r.json() == []
    r = await client.get("/v1/legal-texts/search", params={"q": ""}, headers=inspector_headers)
    assert r.status_code == 422


async def test_search_query_uses_websearch_to_tsquery() -> None:
    import inspect

    from kuzatuv.knowledge import service

    src = inspect.getsource(service.search_legal_texts) + service._SEARCH_SQL_TEMPLATE
    assert "websearch_to_tsquery('simple', :q)" in src and "ts_headline" in src


# --------------------------------------------------------------------------- dictionaries


async def test_dictionary_crud_with_terms(client: httpx.AsyncClient, inspector_headers: dict) -> None:
    body = {
        "code": "drugs",
        "title": "Наркотики",
        "terms": [
            {"term": "  nasha ", "lang": "uz_lat", "fuzzy": True},
            {"term": "наша", "lang": "uz_cyr"},
            {"term": "травка", "lang": "ru"},
        ],
    }
    r = await client.post("/v1/dictionaries", json=body, headers=inspector_headers)
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["terms_count"] == 3 and d["terms_by_lang"] == {"uz_lat": 1, "uz_cyr": 1, "ru": 1}
    assert {t["term"] for t in d["terms"]} == {"nasha", "наша", "травка"}
    did = d["id"]

    assert (await client.post("/v1/dictionaries", json=body, headers=inspector_headers)).status_code == 409

    listed = (await client.get("/v1/dictionaries", headers=inspector_headers)).json()
    assert [x["code"] for x in listed] == ["drugs"] and "terms" not in listed[0]
    assert (await client.get("/v1/dictionaries", params={"code": "drugs"}, headers=inspector_headers)).json()

    r = await client.patch(
        f"/v1/dictionaries/{did}", json={"title": "Наркотические средства"}, headers=inspector_headers
    )
    assert r.status_code == 200 and r.json()["title"] == "Наркотические средства"

    # термины
    r = await client.post(
        f"/v1/dictionaries/{did}/terms", json={"term": "spays", "lang": "uz_lat"}, headers=inspector_headers
    )
    assert r.status_code == 201
    tid = r.json()["id"]
    dup = await client.post(
        f"/v1/dictionaries/{did}/terms", json={"term": "spays", "lang": "uz_lat"}, headers=inspector_headers
    )
    assert dup.status_code == 409
    r = await client.post(
        f"/v1/dictionaries/{did}/terms/bulk",
        json=[{"term": "spays", "lang": "uz_lat"}, {"term": "соль", "lang": "ru"}, {"term": "соль", "lang": "ru"}],
        headers=inspector_headers,
    )
    assert r.status_code == 200
    assert [t["term"] for t in r.json()["added"]] == ["соль"] and len(r.json()["skipped"]) == 2

    r = await client.patch(f"/v1/dictionaries/{did}/terms/{tid}", json={"fuzzy": True}, headers=inspector_headers)
    assert r.status_code == 200 and r.json()["fuzzy"] is True
    r = await client.get(f"/v1/dictionaries/{did}/terms", params={"lang": "uz_lat"}, headers=inspector_headers)
    assert {t["term"] for t in r.json()} == {"nasha", "spays"}

    assert (await client.delete(f"/v1/dictionaries/{did}/terms/{tid}", headers=inspector_headers)).status_code == 204
    assert (await client.delete(f"/v1/dictionaries/{did}/terms/{tid}", headers=inspector_headers)).status_code == 404
    assert (await client.delete(f"/v1/dictionaries/{did}", headers=inspector_headers)).status_code == 204
    assert (await client.get(f"/v1/dictionaries/{did}", headers=inspector_headers)).status_code == 404


async def test_term_validation(client: httpx.AsyncClient, inspector_headers: dict) -> None:
    r = await client.post("/v1/dictionaries", json={"code": "x1", "title": "X"}, headers=inspector_headers)
    did = r.json()["id"]
    bad = [
        {"term": "казино", "lang": "uz_lat"},  # кириллица в uz_lat
        {"term": "kazino", "lang": "uz_cyr"},  # нет кириллицы в uz_cyr
        {"term": "x", "lang": "kz"},  # язык не из списка
        {"term": "   ", "lang": "ru"},
    ]
    for term in bad:
        r = await client.post(f"/v1/dictionaries/{did}/terms", json=term, headers=inspector_headers)
        assert r.status_code == 422, term
    r = await client.post("/v1/dictionaries", json={"code": "Bad Code", "title": "X"}, headers=inspector_headers)
    assert r.status_code == 422


async def test_dictionary_used_by_rule_cannot_be_deleted(client: httpx.AsyncClient, inspector_headers: dict) -> None:
    did = (
        await client.post("/v1/dictionaries", json={"code": "gambling", "title": "G"}, headers=inspector_headers)
    ).json()["id"]
    await client.post(
        "/v1/rules",
        json={
            "code": "ft",
            "title": "t",
            "feature": "forbidden_topic",
            "weight": 40,
            "params": {"dictionaries": ["gambling"]},
        },
        headers=inspector_headers,
    )
    r = await client.delete(f"/v1/dictionaries/{did}", headers=inspector_headers)
    assert r.status_code == 409 and "ft" in r.json()["detail"]
    r = await client.patch(f"/v1/dictionaries/{did}", json={"code": "gambling2"}, headers=inspector_headers)
    assert r.status_code == 409


async def test_get_dictionary_terms_service(client: httpx.AsyncClient, inspector_headers: dict, db_session) -> None:  # type: ignore[no-untyped-def]
    from kuzatuv.knowledge import service

    await client.post(
        "/v1/dictionaries",
        json={"code": "promises", "title": "P", "terms": [{"term": "davolaydi", "lang": "uz_lat", "fuzzy": True}]},
        headers=inspector_headers,
    )
    terms = await service.get_dictionary_terms(db_session, "promises")
    assert [(t.term, t.lang, t.fuzzy) for t in terms] == [("davolaydi", "uz_lat", True)]
    assert terms[0]["term"] == "davolaydi"  # DTO доступен и как словарь
    assert await service.get_dictionary_terms(db_session, "nope") == []
    assert (await service.get_dictionary_by_code(db_session, "promises")).terms_count == 1  # type: ignore[union-attr]
