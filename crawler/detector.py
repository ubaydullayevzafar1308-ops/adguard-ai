"""Детектор финансовой рекламы и фильтр доменов — общие для tg_snowball.py и site_crawler.py."""

import re
from urllib.parse import urlsplit

FIN_WORDS = [
    "кредит", "займ", "микрозайм", "рассрочка", "процент",
    "kredit", "qarz", "foiz", "nasiya", "mikroqarz",
    "қарз", "фоиз",
]
# Граница слова только в начале: "кредит" ловит "кредиты", "кредитов".
FIN_RE = re.compile(r"(?<!\w)(" + "|".join(sorted(map(re.escape, FIN_WORDS), key=len, reverse=True)) + ")", re.I)

# Сильный признак: одного достаточно вместе с финансовым словом, и он перебивает признаки новости.
STRONG_SIGNS = [
    ("#реклама", re.compile(r"#реклама", re.I)),
    ("#reklama", re.compile(r"#reklama", re.I)),
    ("reklama", re.compile(r"(?<![\w#])reklama", re.I)),
    ("homiy", re.compile(r"(?<!\w)homiy", re.I)),
    ("промокод", re.compile(r"(?<!\w)промокод", re.I)),
]
# Обычные признаки: нужно минимум 2 разных вместе с финансовым словом.
MONEY_RE = re.compile(
    r"\d[\d\s.,]{0,20}\s?(?:mln|mlrd|ming|trln|млн|млрд|трлн|тыс\.?|минг)?\.?\s?"
    r"(?:so['ʻ’‘`]?m\w*|сўм\w*|сум(?:ов|а)?(?!\w))",
    re.I,
)
PHONE_RE = re.compile(r"\+\s?998")
BOT_RE = re.compile(r"(?:t|telegram)\.me/\w*bot(?!\w)", re.I)
CTA_RE = re.compile(
    r"(?<!\w)(оформи(?:те|ть)?|получи(?:те|ть)?|заявк\w*|подай(?:те)?|звоните"
    r"|ariza\w*|oling|rasmiylashtiring|batafsil|buyurtma\w*)(?!\w)",
    re.I,
)
# Признаки новости: без сильного признака пост — не реклама. Узбекские — латиницей и кириллицей.
NEWS_RE = re.compile(
    r"(?<!\w)(сообщил\w*|заявил\w*|по данным|ЦБ|Минфин\w*"
    r"|xabar ber\w*|ma['ʻ’‘`]?lum qil\w*|Markaziy bank\w*"
    r"|хабар бер\w*|маълум қил\w*|Марказий банк\w*)(?!\w)",
    re.I,
)

HOST_RE = re.compile(r"^(?=.{4,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:[a-z]{2,63}|xn--[a-z0-9-]{2,59})$")

# Соцсети и площадки: в domains не попадают.
PLATFORM_DOMAINS = {
    "instagram.com", "facebook.com", "youtube.com", "youtu.be", "tiktok.com",
    "t.me", "telegram.me", "telegram.org", "telegram.dog",
    "play.google.com", "apps.apple.com", "google.com",
}
# Госсайты, справочники и новостные сайты Telegram-сидов: рекламу там не ищем. Поддомены исключаются тоже.
EXCLUDED_DOMAINS = {
    "gov.uz", "lex.uz", "cbu.uz", "mf.uz", "stat.uz", "president.uz",
    "wikipedia.org", "wikimedia.org",
    "kun.uz", "daryo.uz", "gazeta.uz",
}


def detect(text, links=()):
    """(is_ad, matched).

    Реклама = финансовое слово + сильный признак, либо финансовое слово + 2 разных обычных признака
    и при этом нет признаков новости. Для сайтов передавать только основной текст страницы (без меню и подвала).
    """
    fin = []
    for m in FIN_RE.finditer(text):
        w = m.group(1).lower()
        if w not in fin:
            fin.append(w)
    if not fin:
        return 0, ""

    strong = [label for label, rx in STRONG_SIGNS if rx.search(text)]
    if strong:
        return 1, ",".join(fin + strong)
    if NEWS_RE.search(text):
        return 0, ""

    signs = []
    if "%" in text:
        signs.append("%")
    m = MONEY_RE.search(text)
    if m:
        signs.append(" ".join(m.group(0).split()))
    if PHONE_RE.search(text):
        signs.append("+998")
    if BOT_RE.search(text) or any(BOT_RE.search(h) for h in links):
        signs.append("бот")
    cta = []
    for m in CTA_RE.finditer(text):
        w = m.group(1).lower()
        if w not in cta:
            cta.append(w)
    if cta:
        signs.append("/".join(cta))

    if len(signs) >= 2:
        return 1, ",".join(fin + signs)
    return 0, ""


def host_key(url_or_host):
    """'https://WWW.Bank.uz/x' или 'www.bank.uz' → 'bank.uz'; None, если это не http(s)-адрес."""
    s = url_or_host.strip()
    if "://" in s:
        u = urlsplit(s)
        if u.scheme not in ("http", "https"):
            return None
        s = u.hostname or ""
    s = s.lower().rstrip(".").removeprefix("www.")
    return s if HOST_RE.match(s) else None


def is_excluded(domain):
    """Соцсеть, площадка, госсайт, справочник или новостной сайт — в domains и в обход не берём."""
    return any(domain == p or domain.endswith("." + p) for p in PLATFORM_DOMAINS | EXCLUDED_DOMAINS)
