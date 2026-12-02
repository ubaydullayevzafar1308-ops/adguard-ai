"""Rule-based detector of financial ads (ported from crawler/tg_snowball.py)."""

import re
from collections.abc import Iterable

FIN_WORDS = [
    "кредит", "займ", "микрозайм", "рассрочка", "процент",
    "kredit", "qarz", "foiz", "nasiya", "mikroqarz",
    "қарз", "фоиз",
]  # fmt: skip
# Word boundary only at the start: "кредит" matches "кредиты", "кредитов".
FIN_RE = re.compile(
    r"(?<!\w)("
    + "|".join(sorted(map(re.escape, FIN_WORDS), key=len, reverse=True))
    + ")",
    re.I,
)

# Strong sign: one is enough together with a financial word.
STRONG_SIGNS = [
    ("#реклама", re.compile(r"#реклама", re.I)),
    ("#reklama", re.compile(r"#reklama", re.I)),
    ("reklama", re.compile(r"(?<![\w#])reklama", re.I)),
    ("homiy", re.compile(r"(?<!\w)homiy", re.I)),
    ("промокод", re.compile(r"(?<!\w)промокод", re.I)),
]
# Regular signs: at least 2 different ones together with a financial word.
MONEY_RE = re.compile(
    r"\d[\d\s.,]*\s?(?:mln|mlrd|ming|trln|млн|млрд|трлн|тыс\.?|минг)?\.?\s?"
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

# Financial word -> sphere of the ad.
SPHERES = {
    "микрозайм": "microloan",
    "mikroqarz": "microloan",
    "займ": "microloan",
    "рассрочка": "installment",
    "nasiya": "installment",
}


def _unique(matches: Iterable[str]) -> list[str]:
    out: list[str] = []
    for w in matches:
        w = w.lower()
        if w not in out:
            out.append(w)
    return out


def detect(text: str, links: Iterable[str] = ()) -> tuple[bool, str | None, list[str]]:
    """(is_ad, sphere, matched).

    Ad = financial word + strong sign, or financial word + 2 different regular signs.
    """
    fin = _unique(m.group(1) for m in FIN_RE.finditer(text))
    if not fin:
        return False, None, []

    strong = [label for label, rx in STRONG_SIGNS if rx.search(text)]

    signs: list[str] = []
    if "%" in text:
        signs.append("%")
    m = MONEY_RE.search(text)
    if m:
        signs.append(" ".join(m.group(0).split()))
    if PHONE_RE.search(text):
        signs.append("+998")
    if BOT_RE.search(text) or any(BOT_RE.search(h) for h in links):
        signs.append("бот")
    cta = _unique(m.group(1) for m in CTA_RE.finditer(text))
    if cta:
        signs.append("/".join(cta))

    if strong or len(signs) >= 2:
        sphere = next((SPHERES[w] for w in fin if w in SPHERES), "credit")
        return True, sphere, fin + strong + signs
    return False, None, []


def classify_ml(text: str) -> float | None:
    """Probability that `text` is a financial ad.

    TODO: fine-tuned XLM-R classifier (ru/uz) to catch ads the rules miss.
    """
    _ = text
    return None
