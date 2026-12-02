import pytest

from app.rules.engine import evaluate, get_rule, get_rules, normalize

# rule -> (positive examples, negative examples). ru + uz (Latin / Cyrillic).
CASES: dict[str, tuple[list[str], list[str]]] = {
    "FIN-01": (
        [
            "Кредит наличными от 19% годовых! Оформите заявку онлайн.",
            "Kredit yillik 24% dan! 50 mln so'mgacha. Ariza qoldiring",
            "Онлайн кредит — йиллик 28%. Қўнғироқ қилинг: +998 90 123 45 67",
        ],
        [
            "Кредит от 19% годовых на срок до 5 лет. Полная стоимость кредита (ПСК) — 21,4%.",
            "Mikroqarz yillik 27% dan, muddati 36 oygacha, kreditning to'liq qiymati — 31%.",
        ],
    ),
    "FIN-02": (
        [
            "Рассрочка 0% без переплат на 12 месяцев на всю технику",
            "BYD Financeʼdan maxsus taklif — SEAL 6 modelini foizsiz boʻlib toʻlab oling",
            "Барча смартфонлар фоизсиз муддатли тўловга",
        ],
        [
            "Рассрочка на 12 месяцев, наценка 10%, скидка 100% на доставку не действует",
            "Nasiya 12 oyga, ustama 15%. Batafsil do'konlarimizda",
        ],
    ),
    "FIN-03": (
        [
            "Займ онлайн — 100% одобрение за 5 минут!",
            "Mikroqarz: ariza rad etilmaydi, pul 10 daqiqada kartangizda",
            "Кафолатланган тасдиқ — 15 дақиқада пул картангизда",
        ],
        [
            "Решение по заявке принимается после проверки кредитной истории",
            "Kafolatlangan daromad bilan investitsiya qiling",
        ],
    ),
    "FIN-07": (
        [
            "Микрозайм до 5 млн сум за 15 минут, без справок",
            "ANORBANK mikrozaymi — 100 000 000 sömgaça, 36 oygaça muddatga",
            "Микроқарз 10 млн сўмгача, 5 дақиқада",
        ],
        [
            "Кредит до 50 млн сум. Оценивайте свои финансовые возможности и риски.",
            "Kredit olishdan oldin qarz yuki va xatarlarni baholang.",
        ],
    ),
    "FIN-08": (
        [
            "Инвестиции с гарантированным доходом 30% в месяц",
            "Kafolatlangan daromad — oyiga 20%! Hoziroq qo'shiling",
            "Кафолатланган даромад: ойига 15%",
        ],
        [
            "Доходность не гарантирована, прошлые результаты не гарантируют будущих",
            "Daromad kafolatlanmaydi, investitsiya xatarlarini baholang",
        ],
    ),
}

POSITIVE = [(code, text) for code, (pos, _) in CASES.items() for text in pos]
NEGATIVE = [(code, text) for code, (_, neg) in CASES.items() for text in neg]


def _by_code(text: str) -> dict[str, dict[str, object]]:
    return {f["rule_code"]: dict(f) for f in evaluate(text)}


@pytest.mark.parametrize(("code", "text"), POSITIVE)
def test_rule_fires(code: str, text: str) -> None:
    found = _by_code(text)
    assert code in found, found
    f = found[code]
    rule = get_rule(code)
    assert rule is not None
    assert f["status"] == rule.status
    assert isinstance(f["quote"], str) and f["quote"] and f["quote"] in text
    assert f"«{f['quote']}»" in str(f["explanation"])
    assert rule.legal_basis in str(f["explanation"])
    assert 0 < float(f["confidence"]) <= 1  # type: ignore[arg-type]


@pytest.mark.parametrize(("code", "text"), NEGATIVE)
def test_rule_does_not_fire(code: str, text: str) -> None:
    assert code not in _by_code(text)


def test_every_enabled_rule_has_ru_and_uz_cases() -> None:
    enabled = {r.code for r in get_rules() if r.enabled}
    assert enabled == set(CASES)
    for pos, neg in CASES.values():
        assert len(pos) >= 2 and len(neg) >= 1


def test_statuses_and_severity() -> None:
    expected = {
        "FIN-01": ("needs_review", "high"),
        "FIN-02": ("needs_review", "high"),
        "FIN-03": ("needs_review", "medium"),
        "FIN-07": ("needs_review", "high"),
        "FIN-08": ("match", "medium"),
    }
    for code, (status, severity) in expected.items():
        rule = get_rule(code)
        assert rule is not None
        assert (rule.status, rule.severity) == (status, severity)


def test_stub_rules_are_disabled() -> None:
    for code in ("FIN-05", "FIN-06"):
        rule = get_rule(code)
        assert rule is not None and not rule.enabled


def test_fin01_names_only_missing_items() -> None:
    f = _by_code("Кредит от 19% годовых на 12 месяцев")["FIN-01"]
    assert "ПСК" in str(f["explanation"])
    assert "срок кредита" not in str(f["explanation"])
    both = _by_code("Кредит от 19% годовых")["FIN-01"]
    assert float(both["confidence"]) > float(f["confidence"])  # type: ignore[arg-type]


def test_long_line_quotes_only_the_match() -> None:
    text = "Слово " * 60 + "одобрим всем " + "слово " * 60
    f = _by_code(text)["FIN-03"]
    assert f["quote"] == "одобрим всем"


def test_normalize_keeps_length() -> None:
    text = "toʻlov sömgaça çiqardimi o‘g‘il ё"
    assert len(normalize(text)) == len(text)


def test_empty_text() -> None:
    assert evaluate("") == []
