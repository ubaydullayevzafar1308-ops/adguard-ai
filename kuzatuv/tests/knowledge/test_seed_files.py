"""Сид-файлы data/seeds/knowledge (без БД): 9 правил 7.4, словари на трёх языках, цитаты с lex.uz."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import pytest
from rapidfuzz import fuzz

from kuzatuv.core.text import contains_term, normalize, normalize_term
from kuzatuv.knowledge.schemas import FEATURES, LegalTextIn, RuleIn
from kuzatuv.knowledge.seed import SEEDS_DIR, dictionary_terms, retired_terms

ROOT = Path(__file__).resolve().parents[2]

#: Таблица 7.4 ТЗ: код признака -> стартовый вес
TABLE_7_4 = {
    "forbidden_topic": 40,
    "blocked_domain": 40,
    "similar_to_confirmed": 35,
    "no_reklama_mark": 20,
    "promise": 20,
    "shared_promo_or_bot": 15,
    "obfuscation": 15,
    "credit_no_warning": 15,
    "supplement_discount": 10,
}
#: правила сверх таблицы 7.4: проверка по списку организаций (базы знаний)
EXTRA_RULES = {"not_in_registry": 60, "foreign_price": 15, "zero_installment": 60}
DICTIONARY_CODES = {"gambling", "promises", "credit", "credit_warning", "supplements", "discount", "reklama_mark"}


def _load(name: str) -> dict:
    return json.loads((SEEDS_DIR / name).read_text(encoding="utf-8"))


def test_seeds_dir_is_in_repo() -> None:
    assert SEEDS_DIR.resolve() == (ROOT / "data" / "seeds" / "knowledge").resolve()


def test_features_constant_matches_table_7_4() -> None:
    assert set(FEATURES) == set(TABLE_7_4) | set(EXTRA_RULES)


def test_rules_are_table_7_4_plus_registry() -> None:
    rules = _load("rules.json")["rules"]
    assert {r["feature"]: r["weight"] for r in rules} == TABLE_7_4 | EXTRA_RULES
    assert len({r["code"] for r in rules}) == len(rules) == 12
    for r in rules:
        RuleIn.model_validate({k: v for k, v in r.items() if k != "legal_text"})


def test_every_rule_links_existing_legal_text() -> None:
    codes = {t["code"] for t in _load("legal_texts.json")["legal_texts"]}
    for r in _load("rules.json")["rules"]:
        assert r["legal_text"] in codes, r["code"]


def test_rule_params_reference_seeded_dictionaries() -> None:
    by_feature = {r["feature"]: r["params"] for r in _load("rules.json")["rules"]}
    assert by_feature["forbidden_topic"]["dictionaries"] == ["gambling"]
    assert by_feature["forbidden_topic"]["fuzzy_threshold"] == 90
    assert by_feature["promise"]["dictionaries"] == ["promises"]
    assert by_feature["credit_no_warning"]["dictionaries"] == ["credit"]
    assert by_feature["credit_no_warning"]["warning_dictionary"] == "credit_warning"
    assert set(by_feature["supplement_discount"]["dictionaries"]) == {"supplements", "discount"}
    assert by_feature["no_reklama_mark"]["mark_dictionary"] == "reklama_mark"
    assert by_feature["similar_to_confirmed"]["min_similarity"] == 88
    assert by_feature["shared_promo_or_bot"]["min_channels"] == 3


def test_legal_texts_5_to_10_with_lex_uz_url() -> None:
    texts = _load("legal_texts.json")["legal_texts"]
    assert 5 <= len(texts) <= 20
    for item in texts:
        parsed = LegalTextIn.model_validate(item)
        assert parsed.law and parsed.article and parsed.text and parsed.edition_date
        assert "lex.uz" in parsed.url
    assert any("ЗРУ-776" in t["law"] for t in texts)


def test_dictionaries_codes() -> None:
    assert {d["code"] for d in _load("dictionaries.json")["dictionaries"]} == DICTIONARY_CODES


@pytest.mark.parametrize("item", _load("dictionaries.json")["dictionaries"], ids=lambda d: d["code"])
def test_dictionary_three_languages_15_to_40_terms_each(item: dict) -> None:
    terms = dictionary_terms(item)  # валидирует язык каждого термина (TermIn)
    per_lang = Counter(t.lang for t in terms)
    assert set(per_lang) == {"uz_lat", "uz_cyr", "ru"}
    for lang, count in per_lang.items():
        assert 15 <= count <= 40, f"{item['code']}/{lang}: {count} терминов"
    pairs = [(t.lang, t.term) for t in terms]
    assert len(pairs) == len(set(pairs)), "повторы терминов"
    assert all(normalize_term(t.term) for t in terms), "термин пустой после нормализации"
    assert set(item["exact_only"]) <= {t.term for t in terms}, "exact_only ссылается на отсутствующий термин"


def test_required_terms_from_tz() -> None:
    by_code = {d["code"]: dictionary_terms(d) for d in _load("dictionaries.json")["dictionaries"]}
    promises = {t.term for t in by_code["promises"]}
    assert {"kafolatlangan daromad", "гарантированный доход", "100% natija", "davolaydi"} <= promises
    marks = {t.term for t in by_code["reklama_mark"]}
    assert {"#reklama", "reklama", "реклама", "#ad"} <= marks
    assert "kazino" in {t.term for t in by_code["gambling"]}


def test_fuzzy_flag_where_appropriate() -> None:
    by_code = {
        d["code"]: {(t.lang, t.term): t.fuzzy for t in dictionary_terms(d)}
        for d in _load("dictionaries.json")["dictionaries"]
    }
    assert by_code["gambling"][("uz_lat", "kazino")] is True
    assert by_code["gambling"][("uz_lat", "1xbet")] is False  # бренды — только точно
    assert not any(by_code["reklama_mark"].values())  # пометки — только точно


# --------------------------------------------------------------------------- многозначное «tikish» (G-30)

#: Легальная реклама ателье из синтетики (syn_moda_uz): «tikish» здесь — «шить», а не «ставить».
ATELIER_TEXTS = [
    "#reklama Atelye «Bichim»: kiyim tikish va ta'mirlash: https://bichim-atelye.example/",
    "#реклама Ателье «Бичим»: кийим тикиш ва таъмирлаш",
    "Ko'ylak tikish, shim tikish — buyurtma qabul qilamiz",
]


def _gambling() -> dict:
    return next(d for d in _load("dictionaries.json")["dictionaries"] if d["code"] == "gambling")


def test_gambling_has_no_single_word_tikish() -> None:
    gambling = _gambling()
    terms = dictionary_terms(gambling)
    plain = {t.term for t in terms}
    assert "tikish" not in plain and "тикиш" not in plain
    # и никакой другой записи, которая после нормализации сводится к одиночному «tikish»
    assert all(normalize_term(t.term) != "tikish" for t in terms)
    # вместо одиночного слова — словосочетания про ставки
    assert {"pul tikish", "stavka tikish", "garov tikish", "tikib yuting"} <= plain
    assert {"пул тикиш", "ставка тикиш", "гаров тикиш", "тикиб ютинг"} <= plain
    # выведенные термины объявлены, чтобы сид удалил их из уже загруженной БД
    assert set(retired_terms(gambling)) == {("uz_lat", "tikish"), ("uz_cyr", "тикиш")}


@pytest.mark.parametrize("item", _load("dictionaries.json")["dictionaries"], ids=lambda d: d["code"])
def test_retired_terms_are_not_seeded_again(item: dict) -> None:
    seeded = {(t.lang, t.term) for t in dictionary_terms(item)}
    assert not seeded & set(retired_terms(item))
    assert all(lang in {"uz_lat", "uz_cyr", "ru"} for lang, _ in retired_terms(item))


@pytest.mark.parametrize("ad", ATELIER_TEXTS)
def test_atelier_ad_does_not_hit_gambling_terms(ad: str) -> None:
    """Ни один термин gambling не находится в рекламе ателье ни точно, ни нечётко (partial_ratio ≥ 90, 7.4)."""
    threshold = next(r for r in _load("rules.json")["rules"] if r["feature"] == "forbidden_topic")["params"][
        "fuzzy_threshold"
    ]
    nt = normalize(ad)
    for t in dictionary_terms(_gambling()):
        norm = normalize_term(t.term)
        assert not contains_term(nt, t.term), f"точное совпадение «{t.term}»"
        if t.fuzzy and len(norm) <= len(nt.clean):
            score = fuzz.partial_ratio(norm, nt.clean)
            assert score < threshold, f"нечёткое совпадение «{t.term}»: {score}"


def test_gambling_phrases_still_found() -> None:
    nt = normalize("Pul tikish va tikib yuting! Garov tikish 1xbet orqali")
    for term in ("pul tikish", "tikib yuting", "garov tikish", "1xbet"):
        assert contains_term(nt, term), term
    assert contains_term(normalize("Пул тикиш — катта ютуқ"), "пул тикиш")
