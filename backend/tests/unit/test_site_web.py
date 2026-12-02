import json
from pathlib import Path

import pytest

from app.collectors.site_web import (
    detect_site,
    filter_links,
    host_key,
    is_excluded,
    normalize_url,
    parse_page,
    url_priority,
)
from app.search.searx import load_queries, parse_results

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


# ----------------------------------------------------------------- link filter


def test_filter_links_drops_social_excluded_and_files() -> None:
    links = [
        "https://t.me/somechannel",
        "https://www.instagram.com/bank/",
        "https://my.gov.uz/ru/service/1",
        "https://lex.uz/docs/1",
        "https://ru.wikipedia.org/wiki/Кредит",
        "https://daryo.uz/2026/12/01/x",
        "https://bank.uz/files/tarif.pdf",
        "mailto:info@bank.uz",
        "https://WWW.Bank.uz/kredit?utm_source=tg&x=1#top",
        "https://bank.uz/kredit?x=1",
        "https://nasiya.example.com/",
    ]
    assert filter_links(links) == [
        "https://www.bank.uz/kredit?x=1",
        "https://bank.uz/kredit?x=1",
        "https://nasiya.example.com/",
    ]


@pytest.mark.parametrize(
    ("domain", "excluded"),
    [
        ("gov.uz", True),
        ("my.gov.uz", True),
        ("cbu.uz", True),
        ("uz.wikipedia.org", True),
        ("youtube.com", True),
        ("kun.uz", True),
        ("hamkorbank.uz", False),
        ("govuz.example.com", False),
    ],
)
def test_is_excluded(domain: str, excluded: bool) -> None:
    assert is_excluded(domain) is excluded


def test_host_key_and_normalize() -> None:
    assert host_key("https://WWW.Bank.uz/x") == "bank.uz"
    assert host_key("ftp://bank.uz") is None
    assert host_key("localhost") is None
    assert normalize_url("https://bank.uz/a/", "../kredit?gclid=1&b=2") == (
        "https://bank.uz/kredit?b=2"
    )
    assert normalize_url("https://bank.uz/", "javascript:void(0)") is None


# ----------------------------------------------------------------- SearXNG


def test_parse_searxng_response() -> None:
    data = json.loads((FIXTURES / "searxng_response.json").read_text("utf-8"))
    assert parse_results(data) == [
        "https://www.tezpul.uz/kredit?id=5",
        "https://tezpul.uz/kredit?id=5",
        "https://nasiya-market.uz/",
    ]


def test_parse_searxng_empty() -> None:
    assert parse_results({}) == []
    assert parse_results({"results": None}) == []


def test_queries_file() -> None:
    queries = load_queries()
    assert 30 <= len(queries) <= 40
    assert len({q["q"] for q in queries}) == len(queries)
    assert {q["lang"] for q in queries} <= {"ru", "uz", "all"}


# ----------------------------------------------------------------- priority


def test_priority_words_first() -> None:
    plain = url_priority("https://bank.uz/about", 1)
    for url in (
        "https://bank.uz/kredit",
        "https://bank.uz/ru/credit-cards",
        "https://bank.uz/nasiya",
        "https://bank.uz/aksiya/1",
        "https://bank.uz/tarif",
        "https://bank.uz/mikroqarz",
    ):
        assert url_priority(url, 2) > plain, url


def test_priority_prefers_shallow_then_short() -> None:
    assert url_priority("https://bank.uz/a", 0) > url_priority("https://bank.uz/a", 1)
    assert url_priority("https://bank.uz/a", 1) > url_priority(
        "https://bank.uz/" + "a" * 80, 1
    )


# ----------------------------------------------------------------- pages


def test_parse_page_links_and_title() -> None:
    html = """<html><head><title> Hamkorbank — Kredit </title></head><body>
    <a href="/kredit">Kredit</a><a href="https://t.me/bank">tg</a>
    <a href="#top">up</a><a href="tel:+998">call</a></body></html>"""
    title, anchors = parse_page(html, "https://hamkorbank.uz/")
    assert title == "Hamkorbank — Kredit"
    assert list(anchors) == ["https://hamkorbank.uz/kredit", "https://t.me/bank"]


def test_detect_site_news_filter() -> None:
    ad = "Kredit yillik 24% dan! 50 mln so'mgacha. Ariza qoldiring: +998 71 200 00 00"
    assert detect_site(ad)[0] is True
    news = "Markaziy bank xabar berishicha, kredit foizlari 24% ga yetdi, 50 mln so'm."
    assert detect_site(news)[0] is False
    strong = "#reklama Mikroqarz 10 mln so'mgacha, Markaziy bank litsenziyasi bilan"
    assert detect_site(strong)[0] is True
