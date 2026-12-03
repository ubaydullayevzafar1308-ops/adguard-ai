"""Скоринг поста без LLM — чистые функции (раздел 7.4 ТЗ). БД и соседи — в ``service.py``.

Вход: нормализованный текст поста (``core.text.normalize``) + OCR-текст картинок с bbox, ссылки, данные graph
(домены и их статус, число каналов у промокода/бота) и smart_search (сходство с подтверждённым креативом).

Признаки и **веса берутся из опубликованного набора правил** (``knowledge.rule_sets``): у каждого правила есть
``feature`` (код признака из 7.4), ``weight`` и ``params``; в этом файле весов нет. Если на один признак в наборе
несколько правил (разные ``code``), признак засчитывается один раз — с максимальным весом.

``score = min(100, Σ weight)``; статус: ``< yellow`` → green, ``< red`` → yellow, иначе red (пороги набора).
"""

from __future__ import annotations

import bisect
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from rapidfuzz import fuzz

from kuzatuv.core.security import UZ_PHONE_RE, mask_phone, mask_phones_for_display, phone_hashes_in_text
from kuzatuv.core.text import NormalizedText, normalize, normalize_term

# --------------------------------------------------------------------------- константы (не веса!)

FEATURES = (
    "forbidden_topic",
    "blocked_domain",
    "similar_to_confirmed",
    "no_reklama_mark",
    "promise",
    "shared_promo_or_bot",
    "obfuscation",
    "credit_no_warning",
    "supplement_discount",
    "not_in_registry",
    "foreign_price",
    "zero_installment",
)

#: rapidfuzz ``partial_ratio`` для нечёткого совпадения термина (7.4: ``partial_ratio ≥ 90``); правило может
#: переопределить через ``params.fuzzy_threshold``.
DEFAULT_FUZZY_THRESHOLD = 90
#: smart_search: сходство с креативом подтверждённого дела, % (7.4 / 7.2: ``≥ 88`` — та же кампания)
DEFAULT_MIN_SIMILARITY = 88
#: промокод или бот в 3+ каналах (7.4)
DEFAULT_MIN_CHANNELS = 3
#: нечёткое сравнение только для терминов от 4 символов (короткие дают ложные совпадения)
MIN_FUZZY_TERM_LEN = 4
#: совпадение с середины слова засчитывается, только если слово почти целиком равно термину
MIN_INNER_WORD_RATIO = 85
#: слова OCR с меньшей уверенностью не используются
OCR_MIN_CONFIDENCE = 0.5
#: максимум вхождений, сохраняемых в признаке
MAX_MATCHES = 20

DEFAULT_DICTIONARIES: dict[str, tuple[str, ...]] = {
    "forbidden_topic": ("gambling",),
    "promise": ("promises",),
    "credit_no_warning": ("credit",),
    "supplement_discount": ("supplements", "discount"),
}
DEFAULT_WARNING_DICTIONARY = "credit_warning"
DEFAULT_MARK_DICTIONARY = "reklama_mark"
COMMERCIAL_SIGNALS = ("link", "bot", "promo", "price", "phone")
DEFAULT_DOMAIN_STATUSES = ("blocked", "blocked_but_active", "mirror")
DEFAULT_ENTITY_TYPES = ("promo", "bot")
DEFAULT_FLAGS = ("mixed_script", "obfuscated")

TELEGRAM_HOSTS = frozenset({"t.me", "telegram.me", "telegram.org", "telegram.dog", "telegra.ph"})

# --------------------------------------------------------------------------- регулярки

#: бот (7.5): ``@[A-Za-z0-9_]{3,32}bot\b`` без учёта регистра
BOT_RE = re.compile(r"@[A-Za-z0-9_]{3,32}bot\b", re.IGNORECASE)
#: промокод (7.5): ``(promokod|промокод|kod|код)\s*[:\-]?\s*([A-Z0-9]{4,15})``
#: (слово — без учёта регистра, код — как есть)
PROMO_RE = re.compile(r"(?<!\w)(?i:promokod|промокод|kod|код)\s*[:\-]?\s*([A-Z0-9]{4,15})\b")
_NUM = r"\d{1,3}(?:[   .,']\d{3})+|\d+(?:[.,]\d+)?"
_MULT = r"(?:\s?(?:ming|минг|тыс\.?|тысяч|mln|млн|million|миллион|k|к))?"
_CURRENCY = (
    r"(?:so['ʻ’`‘]?m|сўм|сум|som|sum|uzs|usd|eur|\$|€|₽|руб(?:\.|лей|ля|ль)?|rubl|у\.\s?е\.|y\.\s?e\.|"
    r"dollar|доллар(?:ов|а)?)"
)
#: цена: «120 000 so'm», «99$», «$ 50», «narxi: 150», «цена 990»
PRICE_RE = re.compile(
    rf"(?<!\w)(?:{_NUM}){_MULT}\s?{_CURRENCY}(?!\w)|(?:\$|€|₽)\s?\d+|"
    rf"(?<!\w)(?:narx(?:i)?|нарх(?:и)?|цена|стоимость|price)\s*[:\-–—]?\s*(?:{_NUM}){_MULT}(?:\s?{_CURRENCY}(?!\w))?",
    re.IGNORECASE,
)
#: ссылка с протоколом прямо в тексте (обычно она есть и в ``links`` поста)
URL_RE = re.compile(r"https?://[^\s<>\"'«»]+", re.IGNORECASE)
_TRIM = "\"'«»„“”()[]{}<>,;:!?…—–."
#: домен в тексте/на картинке (для OCR и доменов без ссылки); TLD — из списка ниже
DOMAIN_RE = re.compile(
    r"(?<![\w@.\-])((?:[a-z0-9](?:[a-z0-9\-]{0,61}[a-z0-9])?\.)+([a-z]{2,24}))(?![\w\-])", re.IGNORECASE
)
COMMON_TLDS = frozenset(
    "uz com ru net org io bet me info xyz club top site online pro biz app cc tv example shop store win vip "
    "casino games link live su kz kg tj by ua co space fun bond icu".split()
)
#: «Reklama uchun: @admin», «по вопросам рекламы» — контакт для заказа рекламы, а не пометка «реклама»
# TODO(вопрос): ментору — считать ли «Reklama uchun: @admin» пометкой? Сейчас — нет (это контакт).
CONTACT_RE = re.compile(
    r"(?<!\w)(?:reklama|реклама)\s+(?:va\s+hamkorlik\s+|ва\s+ҳамкорлик\s+)?"
    r"(?:uchun|bo['ʻ’`‘]?yicha|masalalari|masalasida|учун|бўйича|масалалари)(?!\w)"
    r"|по\s+вопросам\s+рекламы|для\s+рекламы|реклама\s+в\s+(?:канале|нашем)"
    r"|(?<!\w)(?:reklama|реклама)\s*[:：]\s*@\w+",
    re.IGNORECASE,
)


# --- контекст рекламы ставок (проверено на незнакомых каналах, см. eval/)
#: призыв букмекера: промокод, бонус, депозит, скачать приложение, зарегистрироваться, выиграть
BET_CTA_RE = re.compile(
    r"promo\s*-?\s*kod|промо\s*-?\s*код|\bbonus|бонус|depozit|депозит|\bapk\b|yuklab\s*ol|скача[йт]"
    r"|ro['ʻ’`]?y[xh]atdan\s*o|зарегистрир|pul\s+yut|ютинг|yutib\s*ol",
    re.IGNORECASE,
)
#: новость о запрете или блокировке: сама по себе не реклама
BET_NEWS_RE = re.compile(
    r"заблокир|блокиров|bloklan|блоклан|чеклан|cheklan|taqiqla|тақиқла|запрет|запрещ|ogohlantir|огоҳлантир"
    r"|предупрежда|jarima|жарима|штраф|qonunchilik|суд\b|ushlandi|ушланди|fosh\s+etil|фош\s+этил"
    r"|qo['ʻ’`]?lga\s+olin|қўлга\s+олин|musodara|мусодара|задержа|конфиск|\bblock(?:s|ed)\b|\bdetain|\barrest",
    re.IGNORECASE,
)
#: незнакомый букмекер: «topbet», «fairpari» — засчитывается только рядом с призывом (BET_CTA_RE)
BET_NAME_RE = re.compile(r"\b(?!tibet\b|al(?:ph|f)abet\b)[a-z0-9]{2,12}(?:bet|pari|starz)\b", re.IGNORECASE)
#: «ставка» как оклад или процент («to'liq stavka», «yillik stavka», «процентная ставка») — не азартные игры
RATE_TERMS = frozenset({"stavka", "stavkalar", "ставка", "ставкалар", "ставки"})
RATE_CONTEXT_RE = re.compile(
    r"(?:to['ʻ’`‘]?liq|yarim|yillik|foiz|soliq|qqs|тўлиқ|ярим|йиллик|фоиз|солиқ|ққс|полн|процентн|годов|налогов|уч[её]тн|ключев|базов)\w*\s+$",
    re.IGNORECASE,
)
#: маскировка букв повышает балл только вместе с одним из этих признаков
OBFUSCATION_NEEDS = frozenset({"forbidden_topic", "promise", "blocked_domain"})
#: цена в валюте: у частных объявлений («Spark 7500$») это не нарушение, поэтому тоже только вместе с другим риском
FOREIGN_PRICE_NEEDS = OBFUSCATION_NEEDS | {"not_in_registry", "credit_no_warning", "supplement_discount"}
#: «рассрочка без процентов»: слова о рассрочке рядом с обещанием, что переплаты нет
_APOS = "['ʻ’`‘ʼ]"
_INSTALLMENT = (
    rf"рассроч\w*|muddatli\s+to{_APOS}?lov\w*|муддатли\s+т[ўу]лов\w*|bo{_APOS}?lib\s+to{_APOS}?la\w*"
    r"|б[ўу]либ\s+т[ўу]ла\w*|nasiya\w*|насия\w*"
)
#: «0% первоначальный взнос» — это про взнос, а не про проценты
_ZERO = (
    r"foizsiz\w*|фоизсиз\w*|без\s+процент\w*|без\s+переплат\w*|ustamasiz\w*|устамасиз\w*"
    r"|(?<![\d.,])0\s?%(?!\s*(?:boshlan|бошлан|первонач|аванс))"
)
ZERO_INSTALLMENT_RE = re.compile(
    rf"\b(?:{_INSTALLMENT})[\s\S]{{0,120}}?(?:{_ZERO})|(?:{_ZERO})[\s\S]{{0,120}}?\b(?:{_INSTALLMENT})", re.IGNORECASE
)
#: статья о скрытых наценках или штрафах за такую рекламу: сама по себе не реклама
INSTALLMENT_NEWS_RE = re.compile(
    r"yashirin\s+ustama|яширин\s+устама|скрыт\w+\s+(?:наценк|переплат)|jarima|жарима|штраф|ogohlantir|огоҳлантир",
    re.IGNORECASE,
)
FOREIGN_CURRENCY_RE = re.compile(r"[$€₽]|usd|eur|dollar|доллар|руб|rubl|[yу]\.\s?[eе]\.", re.IGNORECASE)

# --------------------------------------------------------------------------- набор правил


@dataclass(frozen=True, slots=True)
class Term:
    term: str
    norm: str
    fuzzy: bool
    lang: str = ""


@dataclass(frozen=True, slots=True)
class Rule:
    id: int | None
    code: str
    feature: str
    weight: int
    params: Mapping[str, Any]


def _squash(value: str) -> str:
    """Текст для точного поиска организации: без пробелов и знаков, ``x`` и ``h`` не различаются."""
    return re.sub(r"[^a-z0-9]", "", normalize(value).clean).replace("x", "h")


@dataclass(frozen=True)
class Org:
    """Проверенная организация: названия, HMAC телефонов из реестра и подтверждённые каналы."""

    names: frozenset[str]
    phones: frozenset[str] = frozenset()
    channels: frozenset[str] = frozenset()


@dataclass(frozen=True)
class OrgGroup:
    """Проверенные организации по теме (из базы знаний): кому можно рекламировать, например, умру."""

    title: str
    topics: tuple[Term, ...]
    orgs: tuple[Org, ...]

    @classmethod
    def from_any(cls, g: Mapping[str, Any]) -> OrgGroup:
        topics = [(t, normalize_term(t)) for t in g.get("topics") or []]
        orgs = []
        for m in g.get("members") or []:
            # в одной строке можно указать несколько написаний: «Namuna Travel / Намуна Тревел»,
            # а «Misol Travel 1» пишут и без номера
            names = {re.sub(r"(?<=[a-z]{4})\d+$", "", _squash(n)) for n in str(m.get("name") or "").split("/")}
            orgs.append(
                Org(
                    names=frozenset(n for n in names if len(n) >= 5),
                    phones=frozenset(m.get("phones") or ()),
                    channels=frozenset(m.get("channels") or ()),
                )
            )
        return cls(
            title=str(g.get("title") or ""),
            topics=tuple(Term(term=t, norm=n, fuzzy=True, lang="") for t, n in topics if n),
            orgs=tuple(orgs),
        )


@dataclass(frozen=True)
class CompiledRuleSet:
    """Набор правил в удобной для скоринга форме (из ``knowledge.service.get_active_rule_set``)."""

    version: int
    yellow: int
    red: int
    rules: tuple[Rule, ...]
    dictionaries: Mapping[str, tuple[Term, ...]]
    org_groups: tuple[OrgGroup, ...] = ()

    def has_feature(self, feature: str) -> bool:
        return any(r.feature == feature for r in self.rules)

    def rules_for(self, feature: str) -> list[Rule]:
        return [r for r in self.rules if r.feature == feature]

    @classmethod
    def from_any(cls, rs: Any) -> CompiledRuleSet:
        """Из ``RuleSetOut`` (knowledge) или dict той же формы."""
        data = rs.model_dump(mode="json") if hasattr(rs, "model_dump") else dict(rs)
        th = data.get("thresholds") or {}
        rules = tuple(
            Rule(
                id=r.get("id"),
                code=str(r.get("code") or r.get("feature")),
                feature=str(r.get("feature")),
                weight=int(r.get("weight") or 0),
                params=dict(r.get("params") or {}),
            )
            for r in data.get("rules") or []
        )
        dictionaries: dict[str, tuple[Term, ...]] = {}
        for code, d in (data.get("dictionaries") or {}).items():
            terms = []
            for t in d.get("terms") or []:
                norm = t.get("norm") or normalize_term(t.get("term") or "")
                if norm:
                    terms.append(
                        Term(
                            term=t.get("term") or norm, norm=norm, fuzzy=bool(t.get("fuzzy")), lang=t.get("lang") or ""
                        )
                    )
            dictionaries[code] = tuple(terms)
        return cls(
            version=int(data["version"]),
            yellow=int(th["yellow"]),
            red=int(th["red"]),
            rules=rules,
            dictionaries=dictionaries,
            org_groups=tuple(OrgGroup.from_any(g) for g in data.get("org_groups") or []),
        )


def status_for(score: int, yellow: int, red: int) -> str:
    """``< yellow`` → green, ``< red`` → yellow, иначе red."""
    if score < yellow:
        return "green"
    if score < red:
        return "yellow"
    return "red"


# --------------------------------------------------------------------------- сегменты текста


@dataclass(frozen=True, slots=True)
class OcrWordIn:
    text: str
    confidence: float
    bbox: tuple[int, int, int, int]


@dataclass(frozen=True)
class OcrImage:
    media_sha256: str
    words: Sequence[OcrWordIn]
    model: str = ""
    version: str = ""


@dataclass
class Segment:
    """Текст поста (``source="text"``) или текст одной картинки (``source="ocr"``) после нормализации."""

    source: str
    nt: NormalizedText
    media_sha256: str | None = None
    #: для OCR: диапазон каждого слова в ``nt.original`` и его рамка
    word_ranges: list[tuple[int, int]] = field(default_factory=list)
    word_boxes: list[tuple[int, int, int, int]] = field(default_factory=list)
    _starts: list[int] = field(default_factory=list)

    def __post_init__(self) -> None:
        pos = 0
        for w in self.nt.words:
            self._starts.append(pos)
            pos += len(w) + 1

    @property
    def words(self) -> list[str]:
        return self.nt.words

    def bbox_for(self, start: int, end: int) -> list[int] | None:
        """Объединённая рамка слов OCR, пересекающих ``original[start:end]``."""
        if self.source != "ocr":
            return None
        boxes = [b for (s, e), b in zip(self.word_ranges, self.word_boxes, strict=False) if s < end and e > start]
        if not boxes:
            return None
        return [min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)]

    def make_match(self, start: int, end: int, *, fragment: str | None = None, **extra: Any) -> dict[str, Any]:
        if fragment is None:
            orig = self.nt.original
            while start < end and orig[start] in _TRIM:
                start += 1
            while end > start and orig[end - 1] in _TRIM:
                end -= 1
        m: dict[str, Any] = {"fragment": fragment if fragment is not None else self.nt.original[start:end]}
        m["source"] = self.source
        if self.source == "ocr":
            m["bbox"] = self.bbox_for(start, end)
            m["media_sha256"] = self.media_sha256
        else:
            m["start"], m["end"] = start, end
        m.update({k: v for k, v in extra.items() if v is not None})
        return m

    def match_words(self, i: int, j: int, **extra: Any) -> dict[str, Any]:
        spans = self.nt.spans
        return self.make_match(spans[i].start, spans[j].end, **extra)

    def word_at(self, char_pos: int) -> int:
        return max(0, bisect.bisect_right(self._starts, char_pos) - 1)


def text_segment(text: str | None) -> Segment:
    return Segment(source="text", nt=normalize(text or ""))


def ocr_segment(image: OcrImage, min_confidence: float = OCR_MIN_CONFIDENCE) -> Segment | None:
    parts: list[str] = []
    ranges: list[tuple[int, int]] = []
    boxes: list[tuple[int, int, int, int]] = []
    pos = 0
    for w in image.words:
        word = (w.text or "").strip()
        if not word or w.confidence < min_confidence:
            continue
        if parts:
            pos += 1
        ranges.append((pos, pos + len(word)))
        boxes.append(tuple(int(v) for v in w.bbox))  # type: ignore[arg-type]
        parts.append(word)
        pos += len(word)
    if not parts:
        return None
    return Segment(
        source="ocr",
        nt=normalize(" ".join(parts)),
        media_sha256=image.media_sha256,
        word_ranges=ranges,
        word_boxes=boxes,
    )


def build_segments(text: str | None, ocr_images: Iterable[OcrImage] = ()) -> list[Segment]:
    """Сегмент текста поста (первый) + по сегменту на каждую картинку с распознанным текстом."""
    segments = [text_segment(text)]
    for img in ocr_images:
        seg = ocr_segment(img)
        if seg is not None:
            segments.append(seg)
    return segments


# --------------------------------------------------------------------------- поиск терминов


def _is_word_match(clean: str, start: int, found: str, term: str) -> bool:
    """Нечёткое совпадение — слово, а не кусок чужого: «slotlar» внутри «mahsulotlar» (товары) не считается.

    С начала слова допускаются любые окончания («kazinolarda»), с середины — только почти полное совпадение
    («vkazino» из «в к а з и н о»).
    """
    return clean.rfind(" ", 0, start) + 1 == start or fuzz.ratio(found, term) >= MIN_INNER_WORD_RATIO


def find_term(seg: Segment, term: Term, fuzzy_threshold: int = DEFAULT_FUZZY_THRESHOLD) -> dict[str, Any] | None:
    """Вхождение термина: сначала точно (по границам слов), затем, если ``term.fuzzy``, ``partial_ratio ≥ порог``."""
    target = term.norm.split()
    words = seg.words
    if not target or not words:
        return None
    n = len(target)
    for i in range(len(words) - n + 1):
        if words[i : i + n] == target:
            return seg.match_words(i, i + n - 1, term=term.term, kind="exact")
    clean = seg.nt.clean
    if not term.fuzzy or len(term.norm) < MIN_FUZZY_TERM_LEN:
        return None
    offset = 0
    while len(clean) - offset >= len(term.norm):
        al = fuzz.partial_ratio_alignment(term.norm, clean[offset:], score_cutoff=fuzzy_threshold)
        if al is None or al.score < fuzzy_threshold or al.dest_end <= al.dest_start:
            return None
        start, end = offset + al.dest_start, offset + al.dest_end
        i = seg.word_at(start)
        j = max(i, seg.word_at(end - 1))
        if _is_word_match(clean, start, " ".join(words[i : j + 1]), term.norm):
            return seg.match_words(i, j, term=term.term, kind="fuzzy", ratio=round(float(al.score), 1))
        offset = end  # термин нашёлся внутри чужого слова — ищем дальше по тексту
    return None


def find_terms(
    segments: Sequence[Segment],
    terms: Iterable[Term],
    fuzzy_threshold: int = DEFAULT_FUZZY_THRESHOLD,
    *,
    exact_only: bool = False,
) -> list[dict[str, Any]]:
    """Все вхождения терминов во всех сегментах (без повторов одного места), сначала текст, потом OCR."""
    out: list[dict[str, Any]] = []
    seen: set[tuple[Any, ...]] = set()
    for seg in segments:
        for term in terms:
            t = Term(term.term, term.norm, False, term.lang) if exact_only else term
            m = find_term(seg, t, fuzzy_threshold)
            if m is None:
                continue
            key = (m["source"], m.get("media_sha256"), m.get("start"), m.get("end"), tuple(m.get("bbox") or ()))
            if key in seen:
                continue
            seen.add(key)
            out.append(m)
    # точные совпадения раньше нечётких — при равном источнике
    order = {id(m): k for k, m in enumerate(out)}
    out.sort(key=lambda m: (segments_index(segments, m), m.get("kind") != "exact", order[id(m)]))
    return out


def segments_index(segments: Sequence[Segment], match: Mapping[str, Any]) -> int:
    for k, seg in enumerate(segments):
        if seg.source == match.get("source") and seg.media_sha256 == match.get("media_sha256"):
            return k
    return len(segments)


# --------------------------------------------------------------------------- коммерческие сигналы, сущности, домены


def normalize_domain(host: str | None) -> str | None:
    if not host:
        return None
    h = host.strip().lower().rstrip(".")
    if "@" in h:
        h = h.rsplit("@", 1)[1]
    h = h.split(":", 1)[0]
    if h.startswith("www."):
        h = h[4:]
    if "." not in h or not re.fullmatch(r"[a-z0-9.\-]+|xn--[a-z0-9.\-]+", h):
        return None
    return h


def parent_domains(domain: str) -> list[str]:
    """``a.b.example.uz`` → ``[a.b.example.uz, b.example.uz, example.uz]``."""
    labels = domain.split(".")
    return [".".join(labels[i:]) for i in range(0, max(1, len(labels) - 1))]


def link_host(url: str) -> str | None:
    u = url.strip()
    if not re.match(r"^[a-z][a-z0-9+.\-]*://", u, re.IGNORECASE):
        if u.startswith(("?", "#", "/", "mailto:", "tel:", "tg:")):
            return None
        u = "http://" + u
    try:
        return normalize_domain(urlsplit(u).hostname)
    except ValueError:
        return None


def _tme_path(url: str) -> str | None:
    """Путь ссылки t.me без ведущего «/» (``kazino_bot``, ``daryo/123``, ``s/daryo``) или None."""
    host = link_host(url)
    if host not in TELEGRAM_HOSTS:
        return None
    u = url if "://" in url else "http://" + url
    try:
        return urlsplit(u).path.strip("/")
    except ValueError:
        return None


def commercial_links(links: Iterable[str], own_username: str | None) -> list[str]:
    """Внешние ссылки поста. Ссылки на свой канал (пост, хештег ``t.me/s/<канал>?q=``) не считаются."""
    own = (own_username or "").lower()
    out: list[str] = []
    for url in links or ():
        if not url or not isinstance(url, str):
            continue
        host = link_host(url)
        if host is None:
            continue
        path = _tme_path(url)
        if path is not None:
            first = path.split("/")[0].lower()
            if first == "s":
                first = (path.split("/") + [""])[1].lower()
            if not first or (own and first == own):
                continue
        out.append(url)
    return out


def _domain_matches(seg: Segment) -> list[tuple[str, dict[str, Any]]]:
    out = []
    for m in DOMAIN_RE.finditer(seg.nt.original):
        if m.group(2).lower() not in COMMON_TLDS:
            continue
        dom = normalize_domain(m.group(1))
        if dom is None or dom in TELEGRAM_HOSTS:
            continue
        out.append((dom, seg.make_match(m.start(1), m.end(1), kind="domain")))
    return out


@dataclass
class Extracted:
    """Что найдено регулярками в тексте/OCR/ссылках (до обращения к соседям)."""

    links: list[dict[str, Any]] = field(default_factory=list)
    bots: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    promos: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    prices: list[dict[str, Any]] = field(default_factory=list)
    phones: list[dict[str, Any]] = field(default_factory=list)
    #: домен → вхождение (первое)
    domains: dict[str, dict[str, Any]] = field(default_factory=dict)


def extract(segments: Sequence[Segment], links: Iterable[str], own_username: str | None) -> Extracted:
    ex = Extracted()
    all_links = [u for u in (links or []) if isinstance(u, str)]
    if segments and segments[0].source == "text":
        known = set(all_links)
        for m in URL_RE.finditer(segments[0].nt.original):
            url = m.group(0).rstrip(_TRIM)
            if url not in known:
                known.add(url)
                all_links.append(url)
    ext_links = commercial_links(all_links, own_username)
    for url in ext_links:
        ex.links.append({"fragment": url, "source": "text", "kind": "link"})
        path = _tme_path(url)
        if path and path.split("/")[0].lower().endswith("bot") and "/" not in path:
            ex.bots.append(
                (
                    "@" + path.split("/")[0].lower(),
                    {"fragment": "@" + path.split("/")[0], "source": "text", "kind": "bot"},
                )
            )
        host = link_host(url)
        if host and host not in TELEGRAM_HOSTS and host not in ex.domains:
            ex.domains[host] = {"fragment": host, "source": "text", "kind": "domain", "url": url}
    for seg in segments:
        orig = seg.nt.original
        for m in BOT_RE.finditer(orig):
            ex.bots.append((m.group(0).lower(), seg.make_match(m.start(), m.end(), kind="bot")))
        for m in PROMO_RE.finditer(orig):
            ex.promos.append((m.group(1), seg.make_match(m.start(), m.end(), kind="promo")))
        for m in PRICE_RE.finditer(orig):
            ex.prices.append(seg.make_match(m.start(), m.end(), kind="price"))
        for m in UZ_PHONE_RE.finditer(orig):
            # телефон в открытом виде — только в сыром тексте поста; в признаке — маска
            ex.phones.append(seg.make_match(m.start(), m.end(), fragment=mask_phone(m.group(0)), kind="phone"))
        for dom, match in _domain_matches(seg):
            if dom not in ex.domains:
                ex.domains[dom] = match
            if seg.source == "ocr":
                ex.links.append({**match, "kind": "link"})
    return ex


# --------------------------------------------------------------------------- данные соседей


@dataclass(frozen=True)
class DomainCheck:
    """Результат graph для домена: ``is_blocked_or_mirror`` и/или ``domain_status``."""

    domain: str
    blocked: bool | None = None
    status: str | None = None
    match: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class EntityCount:
    """Промокод/бот и число каналов, где он встречается (``graph.channels_count_for_entity``)."""

    type: str
    value: str
    channels: int
    match: Mapping[str, Any] = field(default_factory=dict)


@dataclass
class ScoringInput:
    text: str | None
    links: Sequence[str] = ()
    username: str | None = None
    has_reklama_mark: bool = False
    ocr_images: Sequence[OcrImage] = ()
    domain_checks: Sequence[DomainCheck] = ()
    similarity_to_confirmed: float | None = None
    entity_counts: Sequence[EntityCount] = ()
    #: уже посчитанные сегменты и извлечённое (service строит их до обращения к соседям)
    segments: list[Segment] | None = None
    extracted: Extracted | None = None


@dataclass
class ScoringResult:
    score: int
    status: str
    features: list[dict[str, Any]]
    context: dict[str, Any]


# --------------------------------------------------------------------------- признаки


def _param(rule: Rule, key: str, default: Any) -> Any:
    value = rule.params.get(key) if rule.params else None
    return default if value is None else value


def _terms(rs: CompiledRuleSet, codes: Iterable[str]) -> list[Term]:
    out: list[Term] = []
    for code in codes:
        out.extend(rs.dictionaries.get(code, ()))
    return out


def _feature(rule: Rule, matches: list[dict[str, Any]], details: dict[str, Any] | None = None) -> dict[str, Any]:
    primary = matches[0]
    feat: dict[str, Any] = {
        "code": rule.feature,
        "weight": int(rule.weight),
        "rule_id": rule.id,
        "rule_code": rule.code,
        "fragment": primary.get("fragment") or "",
        "source": primary.get("source", "text"),
    }
    if primary.get("source") == "ocr":
        feat["bbox"] = primary.get("bbox")
        feat["media_sha256"] = primary.get("media_sha256")
    feat["matches"] = [dict(m) for m in matches[:MAX_MATCHES]]
    feat["details"] = details or {}
    return feat


def _dictionary_feature(rule: Rule, rs: CompiledRuleSet, segs: Sequence[Segment]) -> dict[str, Any] | None:
    codes = _param(rule, "dictionaries", DEFAULT_DICTIONARIES.get(rule.feature, ()))
    threshold = int(_param(rule, "fuzzy_threshold", DEFAULT_FUZZY_THRESHOLD))
    matches = find_terms(segs, _terms(rs, codes), threshold)
    if not matches:
        return None
    return _feature(rule, matches, {"dictionaries": list(codes), "fuzzy_threshold": threshold})


def _is_rate(m: Mapping[str, Any], text: str) -> bool:
    return (
        m.get("source") == "text"
        and str(m.get("term", "")).lower() in RATE_TERMS
        and RATE_CONTEXT_RE.search(text[max(0, m["start"] - 24) : m["start"]]) is not None
    )


def _forbidden_topic(rule: Rule, rs: CompiledRuleSet, segs: Sequence[Segment]) -> dict[str, Any] | None:
    """Запрещённая тема: термин словаря либо незнакомый букмекер с призывом; новость о блокировке не считается."""
    feat = _dictionary_feature(rule, rs, segs)
    text = segs[0].nt.original
    if feat is not None:
        kept = [m for m in feat["matches"] if not _is_rate(m, text)]
        if len(kept) < len(feat["matches"]):
            feat = _feature(rule, kept, feat["details"]) if kept else None
    has_cta = BET_CTA_RE.search(text) is not None
    if feat is None:
        name = BET_NAME_RE.search(text) if has_cta else None
        if name is None:
            return None
        return _feature(rule, [segs[0].make_match(name.start(), name.end(), kind="betting_name")])
    if not has_cta and BET_NEWS_RE.search(text) and all(m["source"] == "text" for m in feat["matches"]):
        return None
    return feat


def _credit_no_warning(rule: Rule, rs: CompiledRuleSet, segs: Sequence[Segment]) -> dict[str, Any] | None:
    codes = _param(rule, "dictionaries", DEFAULT_DICTIONARIES["credit_no_warning"])
    warning = _param(rule, "warning_dictionary", DEFAULT_WARNING_DICTIONARY)
    threshold = int(_param(rule, "fuzzy_threshold", DEFAULT_FUZZY_THRESHOLD))
    credit = find_terms(segs, _terms(rs, codes), threshold)
    if not credit:
        return None
    warnings = find_terms(segs, _terms(rs, [warning]), threshold)
    if warnings:
        return None
    return _feature(rule, credit, {"dictionaries": list(codes), "warning_dictionary": warning, "warning_found": False})


def _supplement_discount(rule: Rule, rs: CompiledRuleSet, segs: Sequence[Segment]) -> dict[str, Any] | None:
    codes = list(_param(rule, "dictionaries", DEFAULT_DICTIONARIES["supplement_discount"]))
    require_all = bool(_param(rule, "require_all", True))
    threshold = int(_param(rule, "fuzzy_threshold", DEFAULT_FUZZY_THRESHOLD))
    per_dict = {code: find_terms(segs, _terms(rs, [code]), threshold) for code in codes}
    found = [c for c in codes if per_dict[c]]
    if not found or (require_all and len(found) < len(codes)):
        return None
    matches = [m for c in found for m in per_dict[c]]
    feat = _feature(rule, matches, {"dictionaries": codes, "found": {c: per_dict[c][0]["fragment"] for c in found}})
    feat["fragment"] = " … ".join(per_dict[c][0]["fragment"] for c in found)
    return feat


def _mark_found(
    rule: Rule, rs: CompiledRuleSet, segs: Sequence[Segment], has_mark: bool
) -> tuple[bool, dict[str, Any]]:
    """Есть ли пометка «реклама»: словарь ``reklama_mark`` (точно) + флаг collector'а, без «Reklama uchun: @admin»."""
    code = _param(rule, "mark_dictionary", DEFAULT_MARK_DICTIONARY)
    terms = _terms(rs, [code])
    real: list[dict[str, Any]] = []
    contact: list[dict[str, Any]] = []
    for seg in segs:
        contacts = [(m.start(), m.end()) for m in CONTACT_RE.finditer(seg.nt.original)]
        for m in find_terms([seg], terms, exact_only=True):
            s, e = _match_range(seg, m)
            if s is not None and any(cs < e and ce > s for cs, ce in contacts):
                contact.append(m)
            else:
                real.append(m)
    if not terms:
        present = has_mark
    else:
        present = bool(real) or (has_mark and not contact)
    return present, {
        "has_reklama_mark": has_mark,
        "mark_dictionary": code,
        "mark_found": [m["fragment"] for m in real][:5],
        "contact_only": [m["fragment"] for m in contact][:5],
    }


def _match_range(seg: Segment, m: Mapping[str, Any]) -> tuple[int | None, int | None]:
    if m.get("start") is not None:
        return m["start"], m["end"]
    if seg.source == "ocr" and m.get("bbox") is not None:
        frag = m.get("fragment") or ""
        pos = seg.nt.original.find(frag)
        if pos >= 0:
            return pos, pos + len(frag)
    return None, None


def _no_reklama_mark(
    rule: Rule, rs: CompiledRuleSet, segs: Sequence[Segment], inp: ScoringInput, ex: Extracted
) -> dict[str, Any] | None:
    allowed = tuple(_param(rule, "commercial_signals", COMMERCIAL_SIGNALS))
    found: dict[str, list[dict[str, Any]]] = {
        "link": ex.links,
        "bot": [m for _, m in ex.bots],
        "promo": [m for _, m in ex.promos],
        "price": ex.prices,
        "phone": ex.phones,
    }
    kinds = [k for k in COMMERCIAL_SIGNALS if k in allowed and found[k]]
    if not kinds:
        return None
    present, mark_details = _mark_found(rule, rs, segs, inp.has_reklama_mark)
    if present:
        return None
    matches = [m for k in kinds for m in found[k]]
    return _feature(rule, matches, {"commercial": kinds, **mark_details})


def _not_in_registry(
    rule: Rule, rs: CompiledRuleSet, segs: Sequence[Segment], inp: ScoringInput, ex: Extracted
) -> dict[str, Any] | None:
    """Реклама темы, право на которую есть только у проверенных организаций, а их названия в посте нет."""
    text = segs[0].nt.original
    contact = bool(ex.bots or ex.phones) or mask_phones_for_display(text) != text
    # цена или промокод без контакта бывают и в новостях («задержан при получении $5000 за умру»)
    if not contact and (not (ex.prices or ex.promos) or BET_NEWS_RE.search(text)):
        return None
    known = " ".join([_squash(seg.nt.original) for seg in segs] + [_squash(inp.username or "")])
    phones = phone_hashes_in_text(" ".join(seg.nt.original for seg in segs))
    channel = (inp.username or "").lower()
    for group in rs.org_groups:
        topic = find_terms(segs, group.topics, 100)
        if not topic or any(channel in o.channels or o.phones & phones for o in group.orgs):
            continue
        named = [o for o in group.orgs if any(n in known for n in o.names)]
        if not named:
            return _feature(rule, topic, {"group": group.title})
        # именем лицензированной фирмы может назваться кто угодно: сверяем телефон поста с реестром
        if phones and any(o.phones for o in named):
            reason = "Назван проверенной организацией, но телефон не из реестра"
            return _feature(rule, topic, {"group": group.title, "reason": reason})
    return None


def _foreign_price(rule: Rule, ex: Extracted) -> dict[str, Any] | None:
    found = [m for m in ex.prices if FOREIGN_CURRENCY_RE.search(m.get("fragment") or "")]
    return _feature(rule, found) if found else None


def _zero_installment(rule: Rule, segs: Sequence[Segment]) -> dict[str, Any] | None:
    """Реклама рассрочки «без процентов»: наценка обычно спрятана в цене, поэтому покупателя вводят в заблуждение."""
    if INSTALLMENT_NEWS_RE.search(segs[0].nt.original):
        return None
    found = [
        seg.make_match(m.start(), m.end(), kind="zero_installment")
        for seg in segs
        for m in ZERO_INSTALLMENT_RE.finditer(seg.nt.original)
    ]
    return _feature(rule, found) if found else None


def _obfuscation(rule: Rule, segs: Sequence[Segment]) -> dict[str, Any] | None:
    # только текст поста: OCR сам по себе путает алфавиты, это не маскировка автора
    seg = segs[0]
    flags = seg.nt.flags
    wanted = tuple(_param(rule, "flags", DEFAULT_FLAGS))
    hit = [f for f in wanted if getattr(flags, f, False)]
    if not hit:
        return None
    matches: list[dict[str, Any]] = []
    pos = 0
    for orig, norm in seg.nt.changes:
        start = seg.nt.original.find(orig, pos)
        if start < 0:
            start = seg.nt.original.find(orig)
        if start >= 0:
            pos = start + len(orig)
            matches.append(seg.make_match(start, start + len(orig), normalized=norm, kind="obfuscated"))
        else:
            matches.append({"fragment": orig, "source": "text", "normalized": norm, "kind": "obfuscated"})
    if not matches:
        for m in re.finditer(r"\S+", seg.nt.original):
            tok = m.group(0)
            if re.search(r"[A-Za-z]", tok) and re.search(r"[А-Яа-яЁёЎўҚқҒғҲҳ]", tok):
                matches.append(seg.make_match(m.start(), m.end(), kind="mixed_script"))
                break
    if not matches:
        matches.append({"fragment": seg.nt.original[:80], "source": "text", "kind": "obfuscated"})
    return _feature(
        rule,
        matches,
        {
            "flags": {f: bool(getattr(flags, f, False)) for f in DEFAULT_FLAGS},
            "changes": [list(c) for c in seg.nt.changes[:10]],
        },
    )


def _blocked_domain(rule: Rule, inp: ScoringInput) -> dict[str, Any] | None:
    statuses = tuple(_param(rule, "domain_statuses", DEFAULT_DOMAIN_STATUSES))
    hits = [dc for dc in inp.domain_checks if dc.blocked is True or (dc.status is not None and dc.status in statuses)]
    if not hits:
        return None
    matches = []
    for dc in hits:
        m = dict(dc.match) or {"fragment": dc.domain, "source": "text"}
        m.setdefault("fragment", dc.domain)
        m.setdefault("source", "text")
        m["domain"] = dc.domain
        m["status"] = dc.status
        matches.append(m)
    return _feature(rule, matches, {"domains": [{"domain": d.domain, "status": d.status} for d in hits]})


def similarity_percent(value: float | None) -> float | None:
    """smart_search может вернуть 0..1 или 0..100 — приводим к процентам."""
    if value is None:
        return None
    v = float(value)
    return v * 100.0 if v <= 1.0 else v


def _similar_to_confirmed(rule: Rule, inp: ScoringInput) -> dict[str, Any] | None:
    sim = similarity_percent(inp.similarity_to_confirmed)
    threshold = float(_param(rule, "min_similarity", DEFAULT_MIN_SIMILARITY))
    if sim is None or sim < threshold:
        return None
    frag = f"Сходство {sim:.0f}% с креативом из подтверждённого дела"
    return _feature(
        rule,
        [{"fragment": frag, "source": "text", "kind": "similarity"}],
        {"similarity": round(sim, 1), "min_similarity": threshold},
    )


def _shared_promo_or_bot(rule: Rule, inp: ScoringInput) -> dict[str, Any] | None:
    types = tuple(_param(rule, "entity_types", DEFAULT_ENTITY_TYPES))
    min_channels = int(_param(rule, "min_channels", DEFAULT_MIN_CHANNELS))
    hits = [e for e in inp.entity_counts if e.type in types and e.channels >= min_channels]
    if not hits:
        return None
    hits = sorted(hits, key=lambda e: (-e.channels, e.type, e.value))
    matches = []
    for e in hits:
        m = dict(e.match) or {"fragment": e.value, "source": "text"}
        m.setdefault("fragment", e.value)
        m.setdefault("source", "text")
        m.update({"entity_type": e.type, "value": e.value, "channels": e.channels})
        matches.append(m)
    return _feature(
        rule,
        matches,
        {
            "min_channels": min_channels,
            "entities": [{"type": e.type, "value": e.value, "channels": e.channels} for e in hits],
        },
    )


def evaluate_rule(
    rule: Rule, rs: CompiledRuleSet, segs: Sequence[Segment], inp: ScoringInput, ex: Extracted
) -> dict[str, Any] | None:
    f = rule.feature
    if f == "forbidden_topic":
        return _forbidden_topic(rule, rs, segs)
    if f == "promise":
        return _dictionary_feature(rule, rs, segs)
    if f == "credit_no_warning":
        return _credit_no_warning(rule, rs, segs)
    if f == "supplement_discount":
        return _supplement_discount(rule, rs, segs)
    if f == "no_reklama_mark":
        return _no_reklama_mark(rule, rs, segs, inp, ex)
    if f == "not_in_registry":
        return _not_in_registry(rule, rs, segs, inp, ex)
    if f == "foreign_price":
        return _foreign_price(rule, ex)
    if f == "zero_installment":
        return _zero_installment(rule, segs)
    if f == "obfuscation":
        return _obfuscation(rule, segs)
    if f == "blocked_domain":
        return _blocked_domain(rule, inp)
    if f == "similar_to_confirmed":
        return _similar_to_confirmed(rule, inp)
    if f == "shared_promo_or_bot":
        return _shared_promo_or_bot(rule, inp)
    return None  # неизвестный признак: правило есть, а вычислителя нет — пропускаем


def score_post(inp: ScoringInput, rs: CompiledRuleSet) -> ScoringResult:
    """Признаки, балл и статус поста по набору правил ``rs``. Детерминировано для одинаковых входов."""
    segs = inp.segments if inp.segments is not None else build_segments(inp.text, inp.ocr_images)
    ex = inp.extracted if inp.extracted is not None else extract(segs, inp.links, inp.username)

    by_feature: dict[str, dict[str, Any]] = {}
    unknown: list[str] = []
    for rule in rs.rules:
        if rule.feature not in FEATURES:
            unknown.append(rule.code)
            continue
        feat = evaluate_rule(rule, rs, segs, inp, ex)
        if feat is None:
            continue
        prev = by_feature.get(rule.feature)
        if prev is None or feat["weight"] > prev["weight"]:
            if prev is not None:
                feat["details"].setdefault("also_rules", []).append(prev["rule_code"])
            by_feature[rule.feature] = feat
        else:
            prev["details"].setdefault("also_rules", []).append(rule.code)

    # TODO(вопрос): в 7.4 «obfuscation» даёт +15 и сам по себе. На реальных каналах он срабатывал на обычных новостях
    # и магазинах (21 ложная тревога из 234 против 3), поэтому учитывается только вместе с другим риском.
    if not OBFUSCATION_NEEDS & by_feature.keys():
        by_feature.pop("obfuscation", None)
    if not FOREIGN_PRICE_NEEDS & by_feature.keys():
        by_feature.pop("foreign_price", None)

    features = sorted(by_feature.values(), key=lambda f: (-f["weight"], FEATURES.index(f["code"])))
    score = max(0, min(100, sum(int(f["weight"]) for f in features)))
    status = status_for(score, rs.yellow, rs.red)
    text_seg = segs[0]
    context: dict[str, Any] = {
        "text_flags": {"mixed_script": text_seg.nt.flags.mixed_script, "obfuscated": text_seg.nt.flags.obfuscated},
        "ocr": [
            {"media_sha256": img.media_sha256, "words": len(img.words), "model": img.model, "version": img.version}
            for img in inp.ocr_images
        ],
        "domains": sorted({d.domain for d in inp.domain_checks} | set(ex.domains)),
        "similarity_to_confirmed": similarity_percent(inp.similarity_to_confirmed),
        "entities": [{"type": e.type, "value": e.value, "channels": e.channels} for e in inp.entity_counts],
        "commercial": {
            "links": len(ex.links),
            "bots": sorted({b for b, _ in ex.bots}),
            "promos": sorted({p for p, _ in ex.promos}),
            "prices": len(ex.prices),
            "phones": len(ex.phones),
        },
        "thresholds": {"yellow": rs.yellow, "red": rs.red},
    }
    if unknown:
        context["unknown_rules"] = unknown
    return ScoringResult(score=score, status=status, features=features, context=context)
