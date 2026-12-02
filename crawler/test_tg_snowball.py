"""Тесты детектора рекламы (detector.py) и паузы tg_snowball. Запуск: crawler/.venv/bin/python crawler/test_tg_snowball.py"""

import unittest
from unittest import mock

import detector
import tg_snowball as tg

ADS = [
    ("микрозайм + сумма + бот + призыв",
     "Срочный микрозайм до 5 000 000 сум за 15 минут! Оформите онлайн: https://t.me/tezpul_bot",
     ["https://t.me/tezpul_bot"]),
    ("kredit + % + сумма + телефон + ariza",
     "Kredit yillik 24% dan! 50 mln so'mgacha. Ariza qoldiring: +998 71 200 00 00",
     []),
    ("nasiya + #reklama (сильный признак)",
     "#reklama Nasiya savdo: barcha smartfonlar 12 oyga muddatli to'lov bilan",
     []),
    ("кредит + % + телефон (кириллица узб.)",
     "Онлайн кредит — йиллик 28%. Қўнғироқ қилинг: +998 90 123 45 67",
     []),
    ("рассрочка + промокод (сильный признак)",
     "Рассрочка без переплат на 12 месяцев на всю технику. Промокод SALE10 на сайте",
     ["https://example-shop.uz/"]),
]

NEWS = [
    ("госдолг: қарз + фоиз + ссылка, но признаков рекламы нет",
     "Давлат қарзи 49 млрд долларга яқинлашди. Пуллар нимага ишлатилган?\n"
     "2026 йил 1 октябр ҳолатига Ўзбекистоннинг давлат қарзи 48 млрд 863 млн долларни ташкил этди. "
     "Кредитларнинг тенг ярми давлат бюджетини қўллаб-қувватлаш учун жалб қилинган. "
     "Қарзнинг катта қисми қуйидаги валюталарда олинган: доллардаги кредитлар — 61 фоиз, "
     "ўзбек сўмидаги — 15 фоиз, евродаги – 8 фоиз, япон иенасидаги — 5,8 фоиз.\n"
     "👉 https://kun.uz/kr/04725834\nKun.uz расмий канали",
     ["https://kun.uz/kr/04725834"]),
    ("кредит + только %",
     "Объём кредитов в экономике Узбекистана за год вырос на 12%, сообщил Центробанк.",
     ["https://cbu.uz/ru/press_center/"]),
    ("foiz + только batafsil",
     "Markaziy bank asosiy stavkani 14 foizda saqlab qoldi. Batafsil: https://daryo.uz/k/2026/12/01/",
     ["https://daryo.uz/k/2026/12/01/"]),
    ("рассрочка + только призыв (заявки)",
     "Правительство продлило программу льготной рассрочки для фермеров. Заявки принимаются до 1 марта.",
     []),
    ("qarz + только %",
     "Aholining banklar oldidagi qarzi 2026-yilda 18% ga oshdi.",
     []),
    # Два обычных признака (% и сумма), но есть признаки новости и нет сильного признака.
    ("ЦБ сообщил: кредит + % + сумма",
     "ЦБ сообщил, что объём кредитов за 10 месяцев вырос на 12% и достиг 500 трлн сум.",
     []),
    ("Markaziy bank ma'lum qildi: kredit + % + so'm",
     "Markaziy bank ma'lum qildi: kreditlar hajmi 20% ga oshib, 300 trln so'mga yetdi.",
     []),
]

# Признак новости не спасает, если есть сильный признак рекламы.
NEWS_WITH_STRONG = ("#reklama Kredit 18% dan. Markaziy bank litsenziyasi №25", [])


class DetectorTest(unittest.TestCase):
    def test_ads(self):
        for label, text, links in ADS:
            with self.subTest(label):
                is_ad, matched = detector.detect(text, links)
                self.assertEqual(is_ad, 1, matched)

    def test_news(self):
        for label, text, links in NEWS:
            with self.subTest(label):
                is_ad, matched = detector.detect(text, links)
                self.assertEqual(is_ad, 0, matched)

    def test_news_markers_matter(self):
        # Последние два примера без признаков новости были бы рекламой: проверяем, что тест не пустой.
        for _, text, links in NEWS[-2:]:
            plain = detector.NEWS_RE.sub("", text)
            self.assertEqual(detector.detect(plain, links)[0], 1, plain)
        self.assertEqual(detector.detect(*NEWS_WITH_STRONG)[0], 1)


class FakeResponse:
    def __init__(self, status, headers=None):
        self.status_code = status
        self.headers = headers or {}


class PacerTest(unittest.TestCase):
    @mock.patch("tg_snowball.time.sleep")
    def test_429_doubles_and_streak_speeds_up(self, sleep):
        client = mock.Mock()
        pacer = tg.Pacer()

        client.get.side_effect = [FakeResponse(429, {"Retry-After": "7"}), FakeResponse(200)]
        pacer.get(client, "u")
        self.assertIn(mock.call(7), sleep.call_args_list)
        self.assertEqual(pacer.pause, 6.0)

        client.get.side_effect = [FakeResponse(429), FakeResponse(429), FakeResponse(429)]
        with self.assertRaises(RuntimeError):
            pacer.get(client, "u")
        self.assertIn(mock.call(60), sleep.call_args_list)
        self.assertEqual(pacer.pause, 30.0)  # 6 → 12 → 24 → 30 (потолок)

        client.get.side_effect = None
        client.get.return_value = FakeResponse(200)
        for _ in range(49):
            pacer.get(client, "u")
        self.assertEqual(pacer.pause, 30.0)
        pacer.get(client, "u")
        self.assertEqual(pacer.pause, 24.0)
        for _ in range(50 * 20):
            pacer.get(client, "u")
        self.assertEqual(pacer.pause, 3.0)  # пол


if __name__ == "__main__":
    unittest.main(verbosity=2)
