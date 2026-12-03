r"""Извлечение улик регулярками раздела 7.5 ТЗ (чистые функции, без БД и сети).

Источники: ``links`` поста, текст поста, OCR-текст картинок, HTML лендинга.

* бот: ``@[A-Za-z0-9_]{3,32}bot\b`` (без учёта регистра) → username без «@» в нижнем регистре;
* телефон UZ: ``\+?998[\s\-]?\(?\d{2}\)?[\s\-]?\d{3}[\s\-]?\d{2}[\s\-]?\d{2}`` → **только** ``hash_phone()``
  (и маска для экрана);
* промокод: ``(promokod|промокод|kod|код)\s*[:\-]?\s*([A-Z0-9]{4,15})`` → код;
* Яндекс Метрика: ``ym\((\d{5,10}),\s*['"]init`` | ``mc\.yandex\.ru/watch/(\d+)`` → ``metrika:<id>``;
* Google: ``G-[A-Z0-9]{6,12}`` | ``UA-\d{4,10}-\d{1,4}`` | ``GTM-[A-Z0-9]{4,8}`` → ``ga:`` / ``ua:`` / ``gtm:<id>``;
* Facebook Pixel: ``fbq\(['"]init['"],\s*['"](\d{10,20})`` → ``fb:<id>``.

К регуляркам из ТЗ добавлены только границы слова (ограничители ``(?<!…)``/``(?!…)``), чтобы не ловить
кусок более длинного слова: ``@botanik`` — не бот, промокод из 16 символов — не промокод, ``XG-ABCDEF1`` — не
GA. Сами шаблоны 7.5 вставлены в регулярки без изменений.

Телефон в открытом виде из этого модуля не выходит: :func:`extract_phone_hashes` сразу возвращает HMAC и маску.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import parse_qsl, urlsplit

from kuzatuv.core.security import UZ_PHONE_RE, hash_phone, mask_phone

# --------------------------------------------------------------------------- регулярки 7.5 (дословно + границы)

#: бот: ``@[A-Za-z0-9_]{3,32}bot\b`` без учёта регистра; перед «@» не буква/цифра (не e-mail)
BOT_RE = re.compile(r"(?<![A-Za-z0-9_])@([A-Za-z0-9_]{3,32}bot)\b", re.IGNORECASE)
#: бот по ссылке t.me/<name>bot (та же граница имени)
TME_RE = re.compile(r"^(?:https?://)?(?:www\.)?(?:t\.me|telegram\.me|telegram\.dog)/(?:s/)?([A-Za-z0-9_]{3,64})", re.I)
#: телефон UZ — общая регулярка ядра (= 7.5)
PHONE_RE = UZ_PHONE_RE
#: промокод: ключевое слово без учёта регистра, код — строго ``[A-Z0-9]{4,15}`` целиком (не кусок длинного слова)
PROMO_RE = re.compile(
    r"(?<![A-Za-zА-Яа-яЁёЎўҚқҒғҲҳ])(?i:(promokod|промокод|kod|код))\s*[:\-]?\s*([A-Z0-9]{4,15})(?![A-Za-z0-9])"
)
YM_INIT_RE = re.compile(r"ym\((\d{5,10}),\s*['\"]init")
YM_WATCH_RE = re.compile(r"mc\.yandex\.ru/watch/(\d+)")
GA4_RE = re.compile(r"(?<![A-Za-z0-9_-])(G-[A-Z0-9]{6,12})(?![A-Za-z0-9])")
UA_RE = re.compile(r"(?<![A-Za-z0-9_-])(UA-\d{4,10}-\d{1,4})(?![0-9])")
GTM_RE = re.compile(r"(?<![A-Za-z0-9_-])(GTM-[A-Z0-9]{4,8})(?![A-Za-z0-9])")
FB_PIXEL_RE = re.compile(r"fbq\(['\"]init['\"],\s*['\"](\d{10,20})")

#: «голые» URL в тексте/OCR (в ``links`` collector уже кладёт все href)
URL_RE = re.compile(r"https?://[^\s<>\"'«»()\[\]{}]+", re.IGNORECASE)

#: Параметры партнёрских программ в URL (гипотеза operator, 7.5 п. 8)
AFFILIATE_PARAMS = frozenset(
    {
        "aff",
        "aff_id",
        "affid",
        "affiliate",
        "affiliate_id",
        "partner",
        "partner_id",
        "pid",
        "ref",
        "refid",
        "ref_id",
        "referral",
        "subid",
        "sub_id",
        "clickid",
        "click_id",
        "utm_source",
        "utm_campaign",
        "utm_medium",
        "utm_content",
        "promo",
        "campaign_id",
        "offer_id",
    }
)

#: Популярные площадки и соцсети — общий домен с ними не улика (иначе все каналы склеятся в одну «сеть»).
#: TODO(вопрос): список вести в knowledge, если юристы захотят его править.
COMMON_DOMAINS = frozenset(
    {
        "t.me",
        "telegram.me",
        "telegram.dog",
        "telegram.org",
        "telegra.ph",
        "graph.org",
        "youtube.com",
        "youtu.be",
        "m.youtube.com",
        "instagram.com",
        "facebook.com",
        "fb.com",
        "m.facebook.com",
        "twitter.com",
        "x.com",
        "tiktok.com",
        "vk.com",
        "ok.ru",
        "google.com",
        "goo.gl",
        "play.google.com",
        "apps.apple.com",
        "wikipedia.org",
        "uz.wikipedia.org",
        "ru.wikipedia.org",
        "lex.uz",
        "gov.uz",
        "my.gov.uz",
        "whatsapp.com",
        "wa.me",
        "linkedin.com",
        "yandex.ru",
        "yandex.uz",
        "mail.ru",
        "github.com",
    }
)
#: Сокращатели ссылок: разрешаем (цепочка редиректов), но сам сокращатель — не улика.
SHORTENERS = frozenset(
    {"bit.ly", "tinyurl.com", "cutt.ly", "clck.ru", "t.co", "is.gd", "rb.gy", "shorturl.at", "ow.ly", "u.to", "v.gd"}
)


# --------------------------------------------------------------------------- результаты


@dataclass(frozen=True)
class PhoneEvidence:
    """Телефон — только хеш и маска (сырое значение не хранится)."""

    hash: str
    mask: str


@dataclass
class TextEvidence:
    bots: set[str] = field(default_factory=set)
    phones: dict[str, PhoneEvidence] = field(default_factory=dict)  # hash -> PhoneEvidence
    promos: set[str] = field(default_factory=set)
    trackers: set[str] = field(default_factory=set)
    urls: list[str] = field(default_factory=list)
    channels: set[str] = field(default_factory=set)  # упоминания каналов (t.me/<name>, не боты)

    def merge(self, other: TextEvidence) -> TextEvidence:
        self.bots |= other.bots
        self.phones.update(other.phones)
        self.promos |= other.promos
        self.trackers |= other.trackers
        for url in other.urls:
            if url not in self.urls:
                self.urls.append(url)
        self.channels |= other.channels
        return self

    def is_empty(self) -> bool:
        return not (self.bots or self.phones or self.promos or self.trackers or self.urls or self.channels)


# --------------------------------------------------------------------------- извлечение


def extract_bots(text: str | None) -> set[str]:
    """Боты ``@name_bot`` (регистр не важен) → ``name_bot`` в нижнем регистре."""
    if not text:
        return set()
    return {m.group(1).lower() for m in BOT_RE.finditer(text)}


def extract_phone_hashes(text: str | None) -> dict[str, PhoneEvidence]:
    """Телефоны UZ → ``{hash_phone: PhoneEvidence(hash, mask)}``. Номер в открытом виде не возвращается."""
    out: dict[str, PhoneEvidence] = {}
    if not text:
        return out
    for match in PHONE_RE.finditer(text):
        try:
            digest = hash_phone(match.group(0))
            masked = mask_phone(match.group(0))
        except ValueError:
            continue
        out[digest] = PhoneEvidence(digest, masked)
    return out


def extract_promos(text: str | None) -> set[str]:
    """Промокоды после слов promokod/промокод/kod/код (код — 4–15 символов A-Z0-9)."""
    if not text:
        return set()
    return {m.group(2) for m in PROMO_RE.finditer(text)}


def extract_trackers(text: str | None) -> set[str]:
    """Трекеры: ``metrika:<id>``, ``ga:G-…``, ``ua:UA-…``, ``gtm:GTM-…``, ``fb:<id>``."""
    if not text:
        return set()
    found: set[str] = set()
    found |= {f"metrika:{m.group(1)}" for m in YM_INIT_RE.finditer(text)}
    found |= {f"metrika:{m.group(1)}" for m in YM_WATCH_RE.finditer(text)}
    found |= {f"ga:{m.group(1)}" for m in GA4_RE.finditer(text)}
    found |= {f"ua:{m.group(1)}" for m in UA_RE.finditer(text)}
    found |= {f"gtm:{m.group(1)}" for m in GTM_RE.finditer(text)}
    found |= {f"fb:{m.group(1)}" for m in FB_PIXEL_RE.finditer(text)}
    return found


def extract_urls(text: str | None) -> list[str]:
    if not text:
        return []
    urls: list[str] = []
    for m in URL_RE.finditer(text):
        url = m.group(0).rstrip(".,;:!?…")
        if url not in urls:
            urls.append(url)
    return urls


def telegram_name(url: str) -> str | None:
    """``https://t.me/<name>`` → ``name`` в нижнем регистре (без служебных путей ``joinchat``, ``+…``)."""
    m = TME_RE.match(url.strip())
    if not m:
        return None
    name = m.group(1).lower()
    if name in {"joinchat", "share", "addstickers", "iv", "proxy", "socks", "c", "s"}:
        return None
    return name


def is_bot_name(name: str) -> bool:
    return name.lower().endswith("bot") and len(name) >= 6


def extract_text_evidence(text: str | None) -> TextEvidence:
    """Все улики из текста поста / OCR / HTML (боты, телефоны-хеши, промокоды, трекеры, URL)."""
    ev = TextEvidence(
        bots=extract_bots(text),
        phones=extract_phone_hashes(text),
        promos=extract_promos(text),
        trackers=extract_trackers(text),
    )
    for url in extract_urls(text):
        name = telegram_name(url)
        if name is None:
            ev.urls.append(url)
        elif is_bot_name(name):
            ev.bots.add(name)
        else:
            ev.channels.add(name)
    return ev


def split_links(links: list[str] | None) -> TextEvidence:
    """``links`` поста: t.me-ссылки → боты/каналы, http(s) → URL для разрешения; tel:/mailto: — пропуск."""
    ev = TextEvidence()
    for raw in links or []:
        link = (raw or "").strip()
        if not link:
            continue
        name = telegram_name(link)
        if name is not None:
            (ev.bots if is_bot_name(name) else ev.channels).add(name)
            continue
        scheme = urlsplit(link).scheme.lower()
        if scheme in {"http", "https"} and link not in ev.urls:
            ev.urls.append(link)
    return ev


def normalize_domain(host: str | None) -> str | None:
    """Хост → домен-узел: нижний регистр, без точки в конце, без ``www.``; IDN — в punycode."""
    if not host:
        return None
    host = host.strip().rstrip(".").lower()
    if not host:
        return None
    try:
        host = host.encode("idna").decode("ascii")
    except UnicodeError:
        return None
    if host.startswith("www."):
        host = host[4:]
    return host or None


def domain_of(url: str) -> str | None:
    try:
        return normalize_domain(urlsplit(url).hostname)
    except ValueError:
        return None


def is_evidence_domain(domain: str | None) -> bool:
    """Домен годится в улики: не популярная площадка и не сокращатель ссылок."""
    if not domain or "." not in domain:  # «tg://resolve?…» — не сайт
        return False
    if domain in COMMON_DOMAINS or domain in SHORTENERS:
        return False
    return not any(domain.endswith("." + common) for common in COMMON_DOMAINS)


def has_affiliate_params(url: str) -> bool:
    """В URL есть партнёрские параметры (``aff``, ``ref``, ``utm_source``, ``subid``…)."""
    try:
        query = parse_qsl(urlsplit(url).query, keep_blank_values=True)
    except ValueError:
        return False
    return any(key.lower() in AFFILIATE_PARAMS for key, _ in query)
