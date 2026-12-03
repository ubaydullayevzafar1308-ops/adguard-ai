"""Юнит-тесты регулярок улик раздела 7.5 (раздел 11: «регулярки улик»)."""

from __future__ import annotations

from pathlib import Path

import pytest

from kuzatuv.core.security import hash_phone
from kuzatuv.graph import evidence

# --------------------------------------------------------------------------- бот


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Пиши @Lucky_BOT прямо сейчас", {"lucky_bot"}),
        ("bot: @syn_luckyspin_bot", {"syn_luckyspin_bot"}),
        ("@abcbot.", {"abcbot"}),
        ("@AbcBot и @xyz_Bot", {"abcbot", "xyz_bot"}),
    ],
)
def test_regex_bot_found_case_insensitive(text: str, expected: set[str]) -> None:
    assert evidence.extract_bots(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "@botanik — не бот",  # 7.5-08: @botanik не ловится
        "@abbot",  # перед «bot» меньше 3 символов
        "@lucky_bots",  # после bot нет границы слова
        "mail@supportbot.uz",  # e-mail, не упоминание
        "@" + "a" * 33 + "bot",  # длиннее 32 символов до «bot»
    ],
)
def test_regex_bot_not_found(text: str) -> None:
    assert evidence.extract_bots(text) == set()


def test_regex_bot_pattern_is_tz_pattern() -> None:
    assert "@([A-Za-z0-9_]{3,32}bot)\\b" in evidence.BOT_RE.pattern
    assert evidence.BOT_RE.flags & __import__("re").IGNORECASE


# --------------------------------------------------------------------------- телефон


@pytest.mark.parametrize(
    "raw",
    [
        "+998 90 123-45-67",
        "+998901234567",
        "998 (90) 123 45 67",
        "+998-90-123-45-67",
        "998901234567",
        "+998 (90) 1234567",
    ],
)
def test_regex_phone_formats_hashed(raw: str) -> None:
    found = evidence.extract_phone_hashes(f"Звоните: {raw}!")
    digest = hash_phone("+998901234567")
    assert list(found) == [digest]
    phone = found[digest]
    assert phone.hash == digest and len(digest) == 64
    assert phone.mask == "+998 90 ***-**-67"
    # сырой номер не возвращается ни в каком виде
    assert "1234567" not in repr(found)


def test_regex_phone_not_uz() -> None:
    assert evidence.extract_phone_hashes("+7 900 123-45-67 и 12345") == {}


def test_regex_phone_uses_tz_pattern() -> None:
    assert evidence.PHONE_RE.pattern == r"\+?998[\s\-]?\(?\d{2}\)?[\s\-]?\d{3}[\s\-]?\d{2}[\s\-]?\d{2}"


# --------------------------------------------------------------------------- промокод


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("promokod: LUCKY777", {"LUCKY777"}),
        ("Промокод-ABCD", {"ABCD"}),
        ("промокод: PROFIT30", {"PROFIT30"}),
        ("kod NATURA50 bilan", {"NATURA50"}),
        ("Код:SALE2026", {"SALE2026"}),
        ("PROMOKOD ABCDEFGHIJKLMNO", {"ABCDEFGHIJKLMNO"}),  # 15 символов — граница
    ],
)
def test_regex_promo_found(text: str, expected: set[str]) -> None:
    assert evidence.extract_promos(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "promokod: ABC",  # 3 символа
        "promokod: ABCDEFGHIJKLMNOP",  # 16 символов
        "kod bilan",  # строчные — не код
        "barkod ABCD12",  # «kod» внутри другого слова
    ],
)
def test_regex_promo_not_found(text: str) -> None:
    assert evidence.extract_promos(text) == set()


# --------------------------------------------------------------------------- трекеры


def test_regex_metrika_init() -> None:
    html = '<script>ym(96170431, "init", {clickmap:true});</script>'
    assert evidence.extract_trackers(html) == {"metrika:96170431"}
    assert evidence.extract_trackers("ym(12345678,'init')") == {"metrika:12345678"}
    assert evidence.extract_trackers('ym(1234, "init")') == set()  # меньше 5 цифр


def test_regex_metrika_watch() -> None:
    html = '<img src="https://mc.yandex.ru/watch/95512076" alt="">'
    assert evidence.extract_trackers(html) == {"metrika:95512076"}


def test_regex_google_ga4() -> None:
    assert evidence.extract_trackers("gtag('config', 'G-SYNA7K2Q9P');") == {"ga:G-SYNA7K2Q9P"}
    assert evidence.extract_trackers("G-ABC12") == set()  # меньше 6 символов
    assert evidence.extract_trackers("XG-ABCDEF12") == set()  # кусок другого слова


def test_regex_google_ua() -> None:
    assert evidence.extract_trackers("ga('create', 'UA-12345678-1', 'auto');") == {"ua:UA-12345678-1"}
    assert evidence.extract_trackers("UA-123-1") == set()


def test_regex_google_gtm() -> None:
    assert evidence.extract_trackers("'dataLayer','GTM-SYNA4K');") == {"gtm:GTM-SYNA4K"}
    assert evidence.extract_trackers("GTM-AB1") == set()


def test_regex_facebook_pixel() -> None:
    assert evidence.extract_trackers("fbq('init', '1100000000000001');") == {"fb:1100000000000001"}
    assert evidence.extract_trackers('fbq("init", "123456789012345")') == {"fb:123456789012345"}
    assert evidence.extract_trackers("fbq('init', '123')") == set()


def test_regex_trackers_from_landing_fixture(manifest) -> None:  # type: ignore[no-untyped-def]
    """7.5-04: трекеры из HTML лендинга — на всех статических лендингах синтетики совпадают с manifest."""
    root = Path(__file__).resolve().parents[2] / "sandbox" / "landings"
    checked = 0
    for lp in manifest["landings"]:
        html = (root / lp["file"]).read_text(encoding="utf-8")
        expected = {f"metrika:{x}" for x in lp["trackers"]["metrika"]}
        expected |= {f"ga:{x}" for x in lp["trackers"]["ga"]}
        expected |= {f"gtm:{x}" for x in lp["trackers"]["gtm"]}
        expected |= {f"fb:{x}" for x in lp["trackers"]["fb_pixel"]}
        assert evidence.extract_trackers(html) == expected, lp["url"]
        checked += 1
    assert checked >= 20


# --------------------------------------------------------------------------- текст поста целиком, ссылки


def test_text_evidence_from_synthetic_post(manifest) -> None:  # type: ignore[no-untyped-def]
    post = next(p for p in manifest["posts"] if p["key"] == "B-w1-syn_biznes_xabar")
    ev = evidence.extract_text_evidence(post["text"])
    assert ev.bots == {"syn_profit_bot"}
    assert ev.promos == {"PROFIT30"}
    assert "syn_profit_signals" not in ev.bots  # канал, не бот (упоминание берётся из collector.mentions)
    assert list(ev.phones.values())[0].mask == "+998 90 ***-**-21"
    assert ev.urls == ["https://go.fastprofit.example/?utm_source=syn_biznes_xabar&aff=syn100"]


def test_split_links() -> None:
    ev = evidence.split_links(
        [
            "https://t.me/syn_luckyspin_bot",
            "https://t.me/syn_profit_signals",
            "tel:+998900000011",
            "mailto:a@b.uz",
            "https://luckyspin.example/",
            "https://luckyspin.example/",
        ]
    )
    assert ev.bots == {"syn_luckyspin_bot"}
    assert ev.channels == {"syn_profit_signals"}
    assert ev.urls == ["https://luckyspin.example/"]


def test_domains_and_affiliate() -> None:
    assert evidence.domain_of("https://WWW.Example.COM/path") == "example.com"
    assert evidence.normalize_domain("пример.рф") == "xn--e1afmkfd.xn--p1ai"
    assert not evidence.is_evidence_domain("t.me")
    assert not evidence.is_evidence_domain("m.youtube.com")
    assert not evidence.is_evidence_domain("bit.ly")
    assert evidence.is_evidence_domain("luckyspin.example")
    assert evidence.has_affiliate_params("https://go.fastprofit.example/?utm_source=x&aff=syn100")
    assert evidence.has_affiliate_params("https://luckyspin-win.example/?ref=syn_kino_tv")
    assert not evidence.has_affiliate_params("https://adhub.example/go/slimfit/")


def test_shared_platforms_are_not_evidence() -> None:
    from kuzatuv.graph.evidence import is_evidence_domain

    assert not is_evidence_domain("telegra.ph")
    assert not is_evidence_domain("resolve")  # tg://resolve?domain=…
    assert is_evidence_domain("luckyspin.example")
