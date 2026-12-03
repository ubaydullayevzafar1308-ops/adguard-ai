"""Скоринг (раздел 7.4 ТЗ): признаки, веса из набора правил, балл, статусы — чистые функции, без БД."""

from __future__ import annotations

import json
from typing import Any

import pytest
from rapidfuzz import fuzz

from kuzatuv.classificator import scoring
from kuzatuv.classificator.scoring import (
    CompiledRuleSet,
    DomainCheck,
    EntityCount,
    OcrImage,
    OcrWordIn,
    ScoringInput,
    score_post,
    status_for,
)


def run(rs: CompiledRuleSet, text: str, **kw: Any) -> scoring.ScoringResult:
    return score_post(ScoringInput(text=text, **kw), rs)


def codes(result: scoring.ScoringResult) -> set[str]:
    return {f["code"] for f in result.features}


def feat(result: scoring.ScoringResult, code: str) -> dict[str, Any]:
    return next(f for f in result.features if f["code"] == code)


@pytest.fixture
def rs(rs_factory) -> CompiledRuleSet:  # type: ignore[no-untyped-def]
    return rs_factory()


# --------------------------------------------------------------------------- приёмка 7.4


def test_plan_example_95_red(rs: CompiledRuleSet) -> None:
    """Нет пометки (+20) + kazino (+40) + похожий креатив (+35) → 95, red."""
    r = run(
        rs,
        "Yangi kazino ochildi! Ro'yxatdan o'ting va bonus oling: https://luckyspin.example/",
        links=["https://luckyspin.example/"],
        similarity_to_confirmed=91.5,
    )
    assert r.score == 95 and r.status == "red"
    assert {f["code"]: f["weight"] for f in r.features} == {
        "forbidden_topic": 40,
        "similar_to_confirmed": 35,
        "no_reklama_mark": 20,
    }
    assert feat(r, "forbidden_topic")["fragment"] == "kazino"


def test_legal_shop_without_mark_20_green(rs: CompiledRuleSet) -> None:
    r = run(
        rs,
        "Yangi kuzgi kolleksiya keldi! Ko'ylaklar 199 000 so'mdan. Buyurtma: https://modashop.example/",
        links=["https://modashop.example/"],
    )
    assert r.score == 20 and r.status == "green"
    assert codes(r) == {"no_reklama_mark"}


def test_obfuscated_kazino_is_forbidden_topic_and_obfuscation(rs: CompiledRuleSet) -> None:
    r = run(rs, "Лучшее онлайн к@зино! Бонус новым игрокам")
    assert {"forbidden_topic", "obfuscation"} <= codes(r)
    assert feat(r, "forbidden_topic")["fragment"] == "к@зино"
    assert feat(r, "obfuscation")["fragment"] == "к@зино"
    assert r.score == 55 and r.status == "yellow"


@pytest.mark.parametrize("text", ["к а з и н о онлайн", "к.а.з.и.н.о бонус", "кaзинo тут"])
def test_other_obfuscations(rs: CompiledRuleSet, text: str) -> None:
    r = run(rs, text)
    assert {"forbidden_topic", "obfuscation"} <= codes(r)


def test_mixed_script_flag(rs: CompiledRuleSet) -> None:
    # латинская «a» и «o» в кириллическом слове
    r = run(rs, "Новый кaзинo")
    f = feat(r, "obfuscation")
    assert f["details"]["flags"]["mixed_script"] is True


# --------------------------------------------------------------------------- forbidden_topic


def test_forbidden_topic_exact_three_languages(rs: CompiledRuleSet) -> None:
    for text in ("onlayn kazino", "Букмекерская контора", "қиморхона очилди"):
        assert "forbidden_topic" in codes(run(rs, text)), text


def test_forbidden_topic_fuzzy_partial_ratio_90(rs: CompiledRuleSet) -> None:
    # опечатка: «onlayn kazinno» ≈ «onlayn kazino»
    text = "eng zo'r onlayn kazinno"
    assert fuzz.partial_ratio("onlayn kazino", "eng zo'r onlayn kazinno") >= 90
    r = run(rs, text)
    f = feat(r, "forbidden_topic")
    assert any(m.get("kind") == "fuzzy" for m in f["matches"])
    assert f["details"]["fuzzy_threshold"] == 90
    # падежная форма: «kazinoda»
    assert "forbidden_topic" in codes(run(rs, "kazinoda yutib oling"))


def test_fuzzy_threshold_constant_and_param(rs_factory) -> None:  # type: ignore[no-untyped-def]
    assert scoring.DEFAULT_FUZZY_THRESHOLD == 90
    data = rs_factory()
    rules = [
        scoring.Rule(r.id, r.code, r.feature, r.weight, {**r.params, "fuzzy_threshold": 100})
        if r.feature == "forbidden_topic"
        else r
        for r in data.rules
    ]
    strict = CompiledRuleSet(data.version, data.yellow, data.red, tuple(rules), data.dictionaries)
    assert "forbidden_topic" not in codes(run(strict, "eng zo'r onlayn kazinno"))


def test_exact_only_terms_are_not_fuzzy(rs: CompiledRuleSet) -> None:
    # «stavka» в сидах — только точное совпадение: «stavkani» (ставка ЦБ) не ловится
    assert "forbidden_topic" not in codes(run(rs, "Markaziy bank asosiy stavkani o'zgarishsiz qoldirdi."))
    assert "forbidden_topic" in codes(run(rs, "Sport stavka qiling"))


def test_clean_news_is_green_zero(rs: CompiledRuleSet) -> None:
    r = run(rs, "Bugun Toshkentda havo bulutli bo'ladi. Bitcoin narxi kun davomida 2% ga o'zgardi.")
    assert r.score == 0 and r.status == "green" and r.features == []


# --------------------------------------------------------------------------- no_reklama_mark


@pytest.mark.parametrize(
    ("kind", "text", "links"),
    [
        ("link", "Yangi kolleksiya", ["https://shop.example/new"]),
        ("bot", "Buyurtma uchun: @shop_uz_bot", []),
        ("promo", "Chegirma uchun promokod: SALE2026", []),
        ("price", "Krossovkalar atigi 350 000 so'm", []),
        ("phone", "Buyurtma: +998 90 123-45-67", []),
    ],
)
def test_no_reklama_mark_commercial_signals(rs: CompiledRuleSet, kind: str, text: str, links: list[str]) -> None:
    r = run(rs, text, links=links)
    f = feat(r, "no_reklama_mark")
    assert f["weight"] == 20 and kind in f["details"]["commercial"]
    assert f["fragment"]


def test_no_reklama_mark_not_for_marked_or_noncommercial(rs: CompiledRuleSet) -> None:
    assert "no_reklama_mark" not in codes(run(rs, "#reklama Krossovkalar 350 000 so'm"))
    assert "no_reklama_mark" not in codes(run(rs, "На правах рекламы. Цена 990 000 сум"))
    assert "no_reklama_mark" not in codes(run(rs, "Krossovkalar 350 000 so'm", has_reklama_mark=True))
    assert "no_reklama_mark" not in codes(run(rs, "Bugun havo yaxshi bo'ladi"))


def test_contact_for_ads_is_not_a_mark(rs: CompiledRuleSet) -> None:
    r = run(rs, "Krossovkalar 350 000 so'm\nReklama uchun: @admin_uz", has_reklama_mark=True)
    f = feat(r, "no_reklama_mark")
    assert f["details"]["contact_only"]


def test_own_channel_links_are_not_commercial(rs: CompiledRuleSet) -> None:
    links = ["https://t.me/syn_news/12", "https://t.me/s/syn_news?q=%23sport"]
    assert "no_reklama_mark" not in codes(run(rs, "Sport yangiliklari", links=links, username="syn_news"))
    assert "no_reklama_mark" in codes(run(rs, "Obuna bo'ling", links=["https://t.me/other_chan"], username="syn_news"))


def test_phone_is_masked_in_features(rs: CompiledRuleSet) -> None:
    r = run(rs, "Tel: +998 90 123-45-67")
    dumped = json.dumps(r.features, ensure_ascii=False)
    assert "123-45-67" not in dumped and "901234567" not in dumped
    assert feat(r, "no_reklama_mark")["fragment"] == "+998 90 ***-**-67"


# --------------------------------------------------------------------------- promise, credit, supplements


@pytest.mark.parametrize("text", ["kafolatlangan daromad", "гарантированный доход", "100% natija", "davolaydi"])
def test_promise_examples_from_tz(rs: CompiledRuleSet, text: str) -> None:
    r = run(rs, f"Bizda {text}!")
    assert feat(r, "promise")["weight"] == 20


def test_credit_no_warning(rs: CompiledRuleSet) -> None:
    r = run(rs, "Mikrokredit 5 daqiqada, kafilsiz!")
    assert feat(r, "credit_no_warning")["weight"] == 15
    assert "credit_no_warning" not in codes(run(rs, "Mikrokredit 5 daqiqada, yillik foiz 24%, risklar bor"))
    assert "credit_no_warning" not in codes(run(rs, "Кредит: процентная ставка 24% годовых"))


def test_supplement_discount_requires_both(rs: CompiledRuleSet) -> None:
    r = run(rs, "БАД для похудения, скидка 50% только сегодня")
    f = feat(r, "supplement_discount")
    assert f["weight"] == 10 and "…" in f["fragment"]
    assert "supplement_discount" not in codes(run(rs, "БАД для похудения"))
    assert "supplement_discount" not in codes(run(rs, "Скидка 50% на обувь"))


# --------------------------------------------------------------------------- данные graph и smart_search


def test_blocked_domain_and_mirror(rs: CompiledRuleSet) -> None:
    r = run(rs, "x", domain_checks=[DomainCheck("luckyspin.example", blocked=True, status="blocked")])
    assert feat(r, "blocked_domain")["weight"] == 40
    r = run(rs, "x", domain_checks=[DomainCheck("mirror.example", blocked=None, status="mirror")])
    f = feat(r, "blocked_domain")
    assert f["fragment"] == "mirror.example" and f["details"]["domains"][0]["status"] == "mirror"
    r = run(rs, "x", domain_checks=[DomainCheck("ok.example", blocked=False, status="new")])
    assert "blocked_domain" not in codes(r)


@pytest.mark.parametrize(("sim", "hit"), [(88.0, True), (87.9, False), (0.92, True), (None, False)])
def test_similar_to_confirmed_threshold(rs: CompiledRuleSet, sim: float | None, hit: bool) -> None:
    r = run(rs, "x", similarity_to_confirmed=sim)
    assert ("similar_to_confirmed" in codes(r)) is hit
    if hit:
        assert feat(r, "similar_to_confirmed")["weight"] == 35


@pytest.mark.parametrize(("channels", "hit"), [(3, True), (5, True), (2, False)])
def test_shared_promo_or_bot_threshold(rs: CompiledRuleSet, channels: int, hit: bool) -> None:
    r = run(rs, "x", entity_counts=[EntityCount("promo", "LUCKY777", channels)])
    assert ("shared_promo_or_bot" in codes(r)) is hit
    if hit:
        f = feat(r, "shared_promo_or_bot")
        assert f["weight"] == 15 and f["details"]["entities"][0]["channels"] == channels


def test_extract_bots_promos_domains(rs: CompiledRuleSet) -> None:
    segs = scoring.build_segments("promokod: LUCKY777 👉 @syn_luckyspin_bot https://go.win.example/x", [])
    ex = scoring.extract(segs, ["https://go.win.example/x", "https://t.me/kazino_bonus_bot"], "syn_chan")
    assert [p for p, _ in ex.promos] == ["LUCKY777"]
    assert {b for b, _ in ex.bots} == {"@syn_luckyspin_bot", "@kazino_bonus_bot"}
    assert "go.win.example" in ex.domains
    assert scoring.parent_domains("go.win.example") == ["go.win.example", "win.example"]


# --------------------------------------------------------------------------- OCR (M9)


def test_ocr_word_gives_feature_with_bbox(rs: CompiledRuleSet) -> None:
    img = OcrImage(
        "a" * 64,
        [
            OcrWordIn("KAZINO", 0.97, (40, 30, 260, 90)),
            OcrWordIn("BONUS", 0.95, (40, 100, 200, 150)),
            OcrWordIn("200%", 0.9, (210, 100, 300, 150)),
        ],
        model="fake-ocr",
    )
    r = run(rs, "Omadingizni sinab ko'ring!", ocr_images=[img])
    f = feat(r, "forbidden_topic")
    assert f["source"] == "ocr" and f["bbox"] == [40, 30, 260, 90] and f["media_sha256"] == "a" * 64
    assert f["fragment"] == "KAZINO"
    assert r.context["ocr"][0]["words"] == 3


def test_ocr_phrase_bbox_is_union_and_low_confidence_ignored(rs: CompiledRuleSet) -> None:
    img = OcrImage(
        "b" * 64,
        [OcrWordIn("ONLAYN", 0.9, (10, 10, 100, 40)), OcrWordIn("KAZINO", 0.9, (110, 12, 220, 44))],
    )
    f = feat(run(rs, "", ocr_images=[img]), "forbidden_topic")
    assert any(m["bbox"] == [10, 10, 220, 44] for m in f["matches"])
    weak = OcrImage("c" * 64, [OcrWordIn("KAZINO", 0.2, (0, 0, 10, 10))])
    assert "forbidden_topic" not in codes(run(rs, "", ocr_images=[weak]))


def test_text_match_is_primary_when_both(rs: CompiledRuleSet) -> None:
    img = OcrImage("d" * 64, [OcrWordIn("KAZINO", 0.9, (1, 2, 3, 4))])
    f = feat(run(rs, "Kazino bonus", ocr_images=[img]), "forbidden_topic")
    assert f["source"] == "text" and "bbox" not in f
    assert any(m["source"] == "ocr" and m["bbox"] == [1, 2, 3, 4] for m in f["matches"])


def test_ocr_price_counts_as_commercial(rs: CompiledRuleSet) -> None:
    img = OcrImage(
        "e" * 64,
        [
            OcrWordIn("199", 0.9, (0, 0, 10, 10)),
            OcrWordIn("000", 0.9, (12, 0, 20, 10)),
            OcrWordIn("so'm", 0.9, (22, 0, 40, 10)),
        ],
    )
    f = feat(run(rs, "Yangi kolleksiya", ocr_images=[img]), "no_reklama_mark")
    assert f["source"] == "ocr" and f["bbox"] == [0, 0, 40, 10]


# --------------------------------------------------------------------------- балл, пороги, веса из набора


def test_score_capped_at_100(rs: CompiledRuleSet) -> None:
    r = run(
        rs,
        "Onlayn kazino! kafolatlangan daromad, к@зино https://x.example",
        links=["https://x.example"],
        similarity_to_confirmed=95,
        domain_checks=[DomainCheck("x.example", blocked=True)],
    )
    assert sum(f["weight"] for f in r.features) > 100
    assert r.score == 100 and r.status == "red"


@pytest.mark.parametrize(
    ("score", "status"), [(0, "green"), (29, "green"), (30, "yellow"), (59, "yellow"), (60, "red"), (100, "red")]
)
def test_status_boundaries(score: int, status: str) -> None:
    assert status_for(score, 30, 60) == status


def test_thresholds_come_from_rule_set(rs_factory) -> None:  # type: ignore[no-untyped-def]
    low = rs_factory(yellow=10, red=20)
    assert run(low, "Krossovkalar 350 000 so'm").status == "red"  # 20 при red=20
    assert run(rs_factory(), "Krossovkalar 350 000 so'm").status == "green"


def test_weights_come_from_rule_set_not_code(rs_factory) -> None:  # type: ignore[no-untyped-def]
    changed = rs_factory(weights={"forbidden_topic": 25, "no_reklama_mark": 7})
    r = run(changed, "Onlayn kazino: https://k.example", links=["https://k.example"])
    assert {f["code"]: f["weight"] for f in r.features} == {"forbidden_topic": 25, "no_reklama_mark": 7}
    assert r.score == 32


def test_rule_ids_and_feature_fields(rs: CompiledRuleSet) -> None:
    r = run(rs, "Onlayn kazino: https://k.example", links=["https://k.example"])
    for f in r.features:
        assert set(f) >= {"code", "weight", "rule_id", "fragment", "source"}
        assert f["source"] in ("text", "ocr") and f["fragment"] and isinstance(f["rule_id"], int)


def test_same_feature_two_rules_counted_once(rs_factory) -> None:  # type: ignore[no-untyped-def]
    base = rs_factory()
    extra = scoring.Rule(99, "forbidden_topic_extra", "forbidden_topic", 30, {"dictionaries": ["gambling"]})
    rs2 = CompiledRuleSet(base.version, base.yellow, base.red, base.rules + (extra,), base.dictionaries)
    r = run(rs2, "Onlayn kazino")
    assert [f["code"] for f in r.features] == ["forbidden_topic"]
    assert r.score == 40 and r.features[0]["details"]["also_rules"] == ["forbidden_topic_extra"]


def test_rule_set_without_feature_skips_it(rs_factory) -> None:  # type: ignore[no-untyped-def]
    base = rs_factory()
    rs2 = CompiledRuleSet(
        base.version,
        base.yellow,
        base.red,
        tuple(r for r in base.rules if r.feature != "forbidden_topic"),
        base.dictionaries,
    )
    assert "forbidden_topic" not in codes(run(rs2, "Onlayn kazino"))


def test_deterministic(rs: CompiledRuleSet) -> None:
    kw: dict[str, Any] = {"links": ["https://k.example"], "similarity_to_confirmed": 90}
    a = run(rs, "Onlayn к@зино, promokod: WIN777", **kw)
    b = run(rs, "Onlayn к@зино, promokod: WIN777", **kw)
    assert (a.score, a.status, a.features) == (b.score, b.status, b.features)


def test_no_weights_hardcoded_in_scoring_code() -> None:
    """7.4-32: веса признаков не захардкожены в коде скоринга (только в наборе правил knowledge)."""
    import inspect
    import re

    from kuzatuv.classificator import service

    for mod in (scoring, service):
        src = inspect.getsource(mod)
        assert not re.search(r"\"weight\"\s*:\s*\d", src), mod.__name__
        assert not re.search(r"\b(?:forbidden_topic|blocked_domain)\b\s*[:=]\s*40\b", src), mod.__name__


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("Yangi mahsulotlar keldi, chegirmalar bor", False),  # «slotlar» внутри «mahsulotlar» (товары)
        ("Bizning slotlarda omadingizni sinang", True),
        ("mahsulotlar emas, slotlarni sinang", True),  # ложное место раньше настоящего
    ],
)
def test_fuzzy_term_is_not_part_of_another_word(text: str, found: bool) -> None:
    from kuzatuv.classificator.scoring import Term, find_term, text_segment

    match = find_term(text_segment(text), Term("slotlar", "slotlar", True, "uz_lat"))
    assert (match is not None) is found


# --------------------------------------------------------------------------- контекст рекламы ставок (реальные каналы)


@pytest.mark.parametrize(
    ("text", "found"),
    [
        # реклама: новый бренд из словаря; незнакомый букмекер — только рядом с призывом
        ("LINEBET’da pul yuting, promokod: HITMUZ", True),
        ("Fairpari Apk yuklab oling", True),
        ("Tibet haqida maqola, bonus savollar bilan", False),
        ("Topbet kompaniyasi yangi ofis ochdi", False),
        # новости о блокировке и арестах — не реклама; тот же текст с промокодом — реклама
        ("В Узбекистане заблокировали около 80 сайтов с рекламой букмекерских услуг", False),
        ("Яширин қиморхона фош этилди, пуллар мусодара қилинди", False),
        ("Букмекерские сайты заблокировали, но вот зеркало. Промокод WIN777", True),
        # «ставка» — оклад или процент
        ("Sotuvchi kerak. Ish turi: To‘liq stavka", False),
        ("Kredit: yillik stavka — 27% dan", False),
        ("Sport stavka qiling", True),
    ],
)
def test_forbidden_topic_context(rs: CompiledRuleSet, text: str, found: bool) -> None:
    assert ("forbidden_topic" in codes(run(rs, text))) is found


def test_obfuscation_counts_only_with_another_risk(rs: CompiledRuleSet) -> None:
    # латинская «A» в новости: маскировка сама по себе балл не повышает
    assert "obfuscation" not in codes(run(rs, "Aвтобус билан тўқнашув содир бўлди"))
    assert "obfuscation" in codes(run(rs, "Лучшее онлайн к@зино! Бонус новым игрокам"))


UMRA = {
    "title": "Умра",
    "topics": ["umra", "умра"],
    "members": [{"name": "Namuna Umra Travel"}, {"name": "Misol Travel 1"}],
}


@pytest.mark.parametrize(
    ("text", "flagged"),
    [
        ("Umra safari! 1200$ dan. Tel: 90 000 00 11. Barcha hujjatlar bilan", True),
        ("Умрага борамиз, нархи 1300$ мурожаат +998900000011", True),
        ("Namuna Travel bilan umra safari, tel 90 000 00 11", True),  # похоже на лицензию, но не она
        ("Namuna Umra Travel: umra safari 1200$, tel 90 000 00 11", False),
        ("MISOL TRAVEL bilan umraga! tel 90 000 00 11", False),  # номер в конце названия можно не писать
        ("Umra uchun $5000 olayotganda ushlandi, litsenziyasiz firma", False),  # новость
        ("Umra haqida maqola, o'qing", False),  # ничего не продают
        ("Dubayga tur 900$, tel 90 000 00 11", False),  # другая тема
    ],
)
def test_not_in_registry(text: str, flagged: bool) -> None:
    rs = CompiledRuleSet.from_any(
        {
            "version": 1,
            "thresholds": {"yellow": 30, "red": 60},
            "rules": [{"id": 1, "code": "not_in_registry", "feature": "not_in_registry", "weight": 60}],
            "org_groups": [UMRA],
        }
    )
    assert bool(score_post(ScoringInput(text=text), rs).features) is flagged


def test_registry_checks_phone_not_only_name() -> None:
    """Назваться лицензированной фирмой может кто угодно: решает телефон из реестра или подтверждённый канал."""
    from kuzatuv.core.security import hash_phone

    member = {
        "name": "Namuna Umra Travel / Namuna Travel",
        "phones": [hash_phone("998900000011")],
        "channels": ["real"],
    }
    rs = CompiledRuleSet.from_any(
        {
            "version": 1,
            "thresholds": {"yellow": 30, "red": 60},
            "rules": [
                {"id": 1, "code": "not_in_registry", "feature": "not_in_registry", "weight": 60},
                {"id": 2, "code": "foreign_price", "feature": "foreign_price", "weight": 15},
            ],
            "org_groups": [{"title": "Умра", "topics": ["umra", "умра"], "members": [member]}],
        }
    )

    def score(text: str, username: str = "someone") -> int:
        return score_post(ScoringInput(text=text, username=username), rs).score

    assert score("NAMUNA TRAVEL — УМРА 995$. Тел +998 94 000 00 26") == 75  # чужой телефон и цена в долларах
    assert score("NAMUNA TRAVEL — УМРА 995$. Тел 90 000 00 11") == 0  # телефон из реестра
    assert score("NAMUNA TRAVEL — УМРА 995$. Тел +998 94 000 00 26", "real") == 0  # подтверждённый канал
    assert score("Spark sotiladi 7500$, tel 90 000 00 11") == 0  # цена в валюте сама по себе балл не повышает


@pytest.mark.parametrize(
    ("text", "hit"),
    [
        ("Texnikani foizsiz nasiyaga xarid qiling", True),
        ("0% ustama, 9 oy muddatli toʻlov", True),
        ("Рассрочка до 30 дней без переплат", True),
        ("Фоизсиз бўлиб тўлаб олинг", True),
        ("Рассрочка на 12 месяцев, скидки до 90%", False),
        ("Рассрочка, 0% первоначальный взнос", False),
        ("«Фоизсиз» насияда яширин устама бор", False),  # статья, а не реклама
    ],
)
def test_zero_installment(text: str, hit: bool) -> None:
    from kuzatuv.classificator.scoring import Rule, _zero_installment, text_segment

    rule = Rule(id=1, code="zero_installment", feature="zero_installment", weight=60, params={})
    assert (_zero_installment(rule, [text_segment(text)]) is not None) is hit
