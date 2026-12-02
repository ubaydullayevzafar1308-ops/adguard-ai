import pytest

from app.detect.detector import classify_ml, detect

ADS = [
    (
        "Срочный микрозайм до 5 000 000 сум за 15 минут! Оформите онлайн: https://t.me/tezpul_bot",
        ["https://t.me/tezpul_bot"],
        "microloan",
    ),
    (
        "Kredit yillik 24% dan! 50 mln so'mgacha. Ariza qoldiring: +998 71 200 00 00",
        [],
        "credit",
    ),
    (
        "#reklama Nasiya savdo: barcha smartfonlar 12 oyga muddatli to'lov bilan",
        [],
        "installment",
    ),
    ("Онлайн кредит — йиллик 28%. Қўнғироқ қилинг: +998 90 123 45 67", [], "credit"),
    (
        "Рассрочка без переплат на 12 месяцев на всю технику. Промокод SALE10 на сайте",
        ["https://example-shop.uz/"],
        "installment",
    ),
    (
        "Mikroqarz 10 mln so'mgacha, 5 daqiqada! Batafsil: https://t.me/pulbot",
        ["https://t.me/pulbot"],
        "microloan",
    ),
]

NEWS = [
    (
        "Давлат қарзи 49 млрд долларга яқинлашди. Пуллар нимага ишлатилган?\n"
        "2026 йил 1 октябр ҳолатига Ўзбекистоннинг давлат қарзи 48 млрд 863 млн долларни ташкил этди. "
        "Кредитларнинг тенг ярми давлат бюджетини қўллаб-қувватлаш учун жалб қилинган. "
        "Қарзнинг катта қисми қуйидаги валюталарда олинган: доллардаги кредитлар — 61 фоиз, "
        "ўзбек сўмидаги — 15 фоиз, евродаги – 8 фоиз, япон иенасидаги — 5,8 фоиз.\n"
        "👉 https://kun.uz/kr/04725834\nKun.uz расмий канали",
        ["https://kun.uz/kr/04725834"],
    ),
    (
        "Объём кредитов в экономике Узбекистана за год вырос на 12%, сообщил Центробанк.",
        ["https://cbu.uz/ru/press_center/"],
    ),
    (
        "Markaziy bank asosiy stavkani 14 foizda saqlab qoldi. Batafsil: https://daryo.uz/k/2026/12/01/",
        ["https://daryo.uz/k/2026/12/01/"],
    ),
    (
        "Правительство продлило программу льготной рассрочки для фермеров. Заявки принимаются до 1 марта.",
        [],
    ),
    ("Aholining banklar oldidagi qarzi 2026-yilda 18% ga oshdi.", []),
    ("Toshkentda havo harorati +5 darajagacha pasayadi. #reklama", []),
]


@pytest.mark.parametrize(("text", "links", "sphere"), ADS)
def test_ads(text: str, links: list[str], sphere: str) -> None:
    is_ad, got_sphere, matched = detect(text, links)
    assert is_ad, matched
    assert got_sphere == sphere
    assert matched


@pytest.mark.parametrize(("text", "links"), NEWS)
def test_news(text: str, links: list[str]) -> None:
    is_ad, sphere, matched = detect(text, links)
    assert not is_ad, matched
    assert sphere is None
    assert matched == []


def test_classify_ml_stub() -> None:
    assert classify_ml("кредит") is None
