import pytest

from app.collectors.site_web import is_geo_relevant, uz_signals
from app.detect.ad_type import (
    AGGREGATOR,
    PRODUCT_PAGE,
    PROMO,
    classify_ad_type,
)
from app.rules.engine import evaluate
from app.rules.findings import group_key, normalize_quote, site_key

# ----------------------------------------------------------------- geo filter


def test_uz_signals() -> None:
    text = (
        "Микрозайм до 10 000 000 сум. Звоните +998 71 200 00 00, офис в Ташкенте. "
        "Ariza qoldirish uchun batafsil ma'lumot bilan tanishing"
    )
    assert set(uz_signals(text)) == {"сум", "+998", "Ташкент", "узбекский текст"}
    assert uz_signals("Кредит наличными до 5 млн рублей, звоните 8 800 555-35-35") == []
    assert uz_signals("Кредит в Тошкент шаҳрида") == ["Ташкент", "узбекский текст"]


@pytest.mark.parametrize(
    ("host", "signals", "keep"),
    [
        ("tezpul.uz", [], True),
        ("bank.example.com", ["сум", "+998"], True),
        ("bank.example.com", ["+998"], False),
        ("rsb.ru", ["Ташкент"], False),
        ("zaymi.kz", ["сум", "узбекский текст"], True),
    ],
)
def test_geo_relevance(host: str, signals: list[str], keep: bool) -> None:
    assert is_geo_relevant(host, signals) is keep


# ----------------------------------------------------------------- ad_type


@pytest.mark.parametrize(
    ("kind", "url", "text", "expected"),
    [
        ("tg_channel", "", "Kredit yillik 24% dan", PROMO),
        ("url", "https://bankxizmatlari.uz/uz/credits", "Mikroqarz 24%", AGGREGATOR),
        ("url", "https://bank.uz/credits/tags/kredit-bez-vznosa", "Кредит", AGGREGATOR),
        (
            "url",
            "https://finsite.uz/loans",
            "Микрозаймы: Hamkorbank 24%, Kapitalbank 26%, Anorbank 27%",
            AGGREGATOR,
        ),
        ("url", "https://narxtop.uz/kredit", "Kredit kalkulyatori", AGGREGATOR),
        ("url", "https://hamkorbank.uz/uz/aksiya/123", "Mikroqarz 0%", PROMO),
        (
            "url",
            "https://anorbank.uz/microloan",
            "Специальное предложение: микрозайм до 31 декабря",
            PROMO,
        ),
        (
            "url",
            "https://ru.ipakyulibank.uz/physical/kredity/mikrozaymy/mikrozaym",
            "Микрозайм до 100 млн сум. Подайте заявку онлайн.",
            PRODUCT_PAGE,
        ),
    ],
)
def test_classify_ad_type(kind: str, url: str, text: str, expected: str) -> None:
    assert classify_ad_type(kind, url, text) == expected


# ----------------------------------------------------------------- dedupe


def test_site_key_merges_language_versions() -> None:
    assert site_key("ru.ipakyulibank.uz") == site_key("ipakyulibank.uz")
    assert site_key("www.uz.hamkorbank.uz") == "hamkorbank.uz"
    assert site_key("AnorBank") == "anorbank"
    assert site_key("ruby.uz") == "ruby.uz"  # not a language subdomain


def test_group_key_same_quote_same_site() -> None:
    a = group_key("FIN-02", "ru.bank1.uz", "Рассрочка 0%  без переплат!")
    b = group_key("FIN-02", "bank1.uz", "рассрочка 0% без переплат")
    assert a == b
    assert normalize_quote("«To‘lov foizsiz»") == "to'lov foizsiz"
    assert a != group_key("FIN-01", "bank1.uz", "рассрочка 0% без переплат")
    assert a != group_key("FIN-02", "bank2.uz", "рассрочка 0% без переплат")
    assert a != group_key("FIN-02", "bank1.uz", "рассрочка 0% на 12 месяцев")


# ----------------------------------------------------------------- FIN-07 severity


def _fin07(site: str | None) -> dict[str, object]:
    found = {
        f["rule_code"]: dict(f)
        for f in evaluate("Микрозайм до 5 млн сум за 15 минут", site=site)
    }
    return found["FIN-07"]


@pytest.mark.parametrize("site", ["anorbank", "ru.ipakyulibank.uz", "sqb.uz", "nbu.uz"])
def test_fin07_bank_is_high(site: str) -> None:
    f = _fin07(site)
    assert f["severity"] == "high"
    assert "банк" in str(f["explanation"])


@pytest.mark.parametrize("site", ["tezpul.uz", "bank.uz", "bankxizmatlari.uz", None])
def test_fin07_non_bank_is_low(site: str | None) -> None:
    f = _fin07(site)
    assert f["severity"] == "low"
    assert "ЗРУ-1187" in str(f["explanation"])
    assert "11.02.2027" in str(f["explanation"])


def test_other_rules_keep_their_severity() -> None:
    found = {
        f["rule_code"]: f for f in evaluate("Рассрочка 0% без переплат", site="x.uz")
    }
    assert found["FIN-02"]["severity"] == "high"


def test_geo_domain_level_approval() -> None:
    # a page without signs is kept when another page of the domain had them
    assert is_geo_relevant("infinbank.com", [], host_approved=True) is True
    assert is_geo_relevant("infinbank.com", [], host_approved=False) is False


def test_yandex_is_excluded_platform() -> None:
    from app.collectors.site_web import is_excluded

    assert is_excluded("yandex.ru") and is_excluded("market.yandex.uz")
