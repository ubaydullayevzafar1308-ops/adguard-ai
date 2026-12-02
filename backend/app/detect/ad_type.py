"""Type of an ad, by rules on the URL and the text.

promo        — promotion, banner, Telegram post
product_page — product page on a bank / MFO / shop site
aggregator   — aggregators and comparisons (bankxizmatlari, narxtop, bank.uz, ...)
"""

import re
from urllib.parse import urlsplit

PROMO = "promo"
PRODUCT_PAGE = "product_page"
AGGREGATOR = "aggregator"
AD_TYPES = (PROMO, PRODUCT_PAGE, AGGREGATOR)

AGGREGATOR_DOMAINS = {
    "bank.uz", "banki.uz", "bankxizmatlari.uz", "narxtop.uz", "bankinfo.uz",
    "banklar.uz", "kredit.uz", "mfo.uz", "zaymi.uz", "uzbanks.uz", "pul.uz",
    "banki.ru", "sravni.ru", "vbr.ru", "1000bankov.ru", "bankiros.ru", "finuslugi.ru",
}  # fmt: skip
AGGREGATOR_URL_RE = re.compile(
    r"(compar|sravn|taqqos|reyting|rating|/tags?/|/vse-|/barcha-|/top-?\d|katalog|catalog)",
    re.I,
)
AGGREGATOR_TEXT_RE = re.compile(
    r"(сравн(?:ить|ение|ите)\w*|все предложени\w+|предложени\w+ банков|рейтинг\w*"
    r"|подбор\w* кредит\w*|taqqosla\w*|barcha banklar\w*|banklar takliflari"
    r"|banklar reytingi|eng yaxshi kredit\w*)",
    re.I,
)
# Several different banks named on one page -> a comparison.
BANK_NAMES_RE = re.compile(
    r"(?<!\w)(hamkor\s?bank|ipoteka\s?bank|sqb|trast\s?bank|ofb|agrobank|nbu|milliy bank"
    r"|kapital\s?bank|kapitalbank|anor\s?bank|tbc|aloqa\s?bank|xalq banki|asaka\s?bank"
    r"|turon\s?bank|ipak yo['ʻ’]?li|davr\s?bank|infin\s?bank|orient finans|universal bank"
    r"|hayot bank|mk\s?bank|brb|tenge\s?bank|avo\s?bank|uzum bank|octo\s?bank|garant bank"
    r"|poytaxt bank|apex bank|ziraat|madad invest|smart bank|yangi bank"
    r"|хамкорбанк|ипотека.?банк|агробанк|капиталбанк|анорбанк|алокабанк|асакабанк"
    r"|туронбанк|ипак йули|давр банк|инфинбанк|узум банк|тенге банк)(?!\w)",
    re.I,
)
MIN_BANKS_FOR_AGGREGATOR = 3
PROMO_URL_RE = re.compile(
    r"(aksi|akci|aktsi|akcii|promo|news|novost|yangilik|press|special|maxsus|offer"
    r"|blog|event|konkurs)",
    re.I,
)
PROMO_TEXT_RE = re.compile(
    r"(?<!\w)(акци[яиюей]\w*|aksiya\w*|специальн\w+ предложени\w+|спецпредложени\w+"
    r"|maxsus taklif\w*|promokod\w*|промокод\w*|скидк\w+|chegirma\w*"
    r"|\d{1,2}[-\s]?(?:dekabr|yanvar|fevral|mart)\w*gacha|до \d{1,2} (?:декабря|января|февраля|марта))",
    re.I,
)


def _host(url: str) -> str:
    try:
        host = urlsplit(url).hostname or ""
    except ValueError:
        return ""
    return host.lower().removeprefix("www.")


def _under(host: str, roots: set[str]) -> bool:
    return any(host == r or host.endswith("." + r) for r in roots)


def classify_ad_type(source_kind: str, url: str, text: str) -> str:
    """source_kind: frontier kind (tg_channel | url)."""
    if source_kind == "tg_channel":
        return PROMO
    host = _host(url)
    path = url.split(host, 1)[-1] if host else url
    banks = {
        re.sub(r"[\s'ʻ’]", "", m.group(1).lower()) for m in BANK_NAMES_RE.finditer(text)
    }
    if (
        _under(host, AGGREGATOR_DOMAINS)
        or AGGREGATOR_URL_RE.search(path)
        or AGGREGATOR_TEXT_RE.search(text)
        or len(banks) >= MIN_BANKS_FOR_AGGREGATOR
    ):
        return AGGREGATOR
    if PROMO_URL_RE.search(path) or PROMO_TEXT_RE.search(text):
        return PROMO
    return PRODUCT_PAGE
