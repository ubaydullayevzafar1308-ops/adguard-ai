"""Website collector (ported from crawler/site_crawler.py and crawler/detector.py).

robots.txt is respected, one request per 3 s per domain (shared by all workers via
Redis), up to 10 domains in parallel, depth 2 inside a domain, at most 30 pages per
domain. URLs with kredit/credit/zaym/... go first. Main text via trafilatura.

JS-only sites: main text shorter than JS_MIN_CHARS (or HTTP 403) -> the page is
re-opened in headless Chromium (app/collectors/browser.py, queue "browser").
"""

import asyncio
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser

import httpx
import redis.asyncio as aioredis
import trafilatura
from selectolax.lexbor import LexborHTMLParser

from app.collectors.tg_web import SOCIAL_DOMAINS
from app.core.config import settings
from app.detect.detector import MONEY_RE, PHONE_RE, STRONG_SIGNS, detect

UA_TOKEN = "uz-fin-ads-research-bot"
USER_AGENT = f"{UA_TOKEN}/1.0 (non-commercial research crawler; obeys robots.txt)"
HEADERS = {"User-Agent": USER_AGENT, "Accept-Language": "uz,ru;q=0.9,en;q=0.5"}
TIMEOUT = 20
DOMAIN_DELAY = 3.0
MAX_CRAWL_DELAY = 30.0
CONCURRENCY = 10
MAX_DEPTH = 2
MAX_PAGES_PER_DOMAIN = 30
MAX_BYTES = 3_000_000
MAX_TEXT = 50_000
MAX_LINKS = 300
ROBOTS_TTL = 24 * 3600
JS_MIN_CHARS = 200  # shorter main text after httpx -> render with the browser

PRIORITY_WORDS = (
    "kredit", "credit", "zaym", "qarz", "nasiya", "aksiya", "tarif", "foiz", "loan",
)  # fmt: skip
SKIP_EXT = re.compile(
    r"\.(pdf|jpe?g|png|gif|webp|svg|ico|bmp|zip|rar|7z|gz|docx?|xlsx?|pptx?|mp[34]|avi"
    r"|mov|webm|apk|exe|dmg|css|js|xml|json|rss|woff2?|ttf|eot)$",
    re.I,
)
HOST_RE = re.compile(
    r"^(?=.{4,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:[a-z]{2,63}|xn--[a-z0-9-]{2,59})$"
)
# Social networks and platforms: never crawled.
PLATFORM_DOMAINS = SOCIAL_DOMAINS | {
    "youtu.be", "play.google.com", "apps.apple.com", "google.com", "vk.com", "ok.ru",
    "x.com", "twitter.com", "linkedin.com", "threads.net", "whatsapp.com", "wa.me",
    "yandex.ru", "yandex.com", "yandex.uz", "ya.ru", "yandexcloud.net",
}  # fmt: skip
# Government sites, reference sites and news sites: we do not look for ads there.
# Subdomains are excluded too.
EXCLUDED_DOMAINS = {
    "gov.uz", "lex.uz", "cbu.uz", "mf.uz", "stat.uz", "president.uz", "my.gov.uz",
    "wikipedia.org", "wikimedia.org", "wiktionary.org",
    "kun.uz", "daryo.uz", "gazeta.uz", "uza.uz", "podrobno.uz", "spot.uz",
    "uznews.uz", "xabar.uz", "qalampir.uz", "repost.uz", "sputniknews.uz",
    "uzdaily.uz", "review.uz", "zamin.uz", "nuz.uz", "championat.asia",
    "bbc.com", "rbc.ru", "ria.ru", "tass.ru", "lenta.ru", "reuters.com",
}  # fmt: skip
# Signs of news: without a strong sign a page is not an ad (crawler/detector.py).
NEWS_RE = re.compile(
    r"(?<!\w)(сообщил\w*|заявил\w*|по данным|ЦБ|Минфин\w*"
    r"|xabar ber\w*|ma['ʻ’‘`]?lum qil\w*|Markaziy bank\w*"
    r"|хабар бер\w*|маълум қил\w*|Марказий банк\w*)(?!\w)",
    re.I,
)
# Link text in Uzbek or Russian: Cyrillic, oʻ/gʻ or common Uzbek words.
CYR_RE = re.compile(r"[а-яёўқғҳ]", re.I)
UZ_LAT_RE = re.compile(
    r"(?<!\w)[og][ʻ‘'’`]|(?<!\w)(va|uchun|bilan|haqida|xizmat\w*|batafsil|yangilik\w*"
    r"|ariza|onlayn|to['ʻ‘’`]lov\w*|kredit\w*|omonat\w*|karta\w*)(?!\w)",
    re.I,
)
_STRONG_LABELS = {label for label, _ in STRONG_SIGNS}

# Geo filter: domains outside .uz are kept only with >= 2 Uzbek signs on the page.
MIN_UZ_SIGNALS = 2
FOREIGN_TLDS = (".ru", ".by", ".kz")
CITY_RE = re.compile(r"(?<!\w)(ташкент\w*|toshkent\w*|тошкент\w*|tashkent)", re.I)
UZ_CYR_LETTERS_RE = re.compile(r"[ўқғҳЎҚҒҲ]")
UZ_WORDS_RE = re.compile(
    r"(?<!\w)(uchun|bilan|haqida|batafsil|ariza\w*|to['ʻ‘’`]lov\w*|qarz\w*|foiz\w*"
    r"|muddat\w*|yillik|oylik|so['ʻ‘’`]m\w*|mikroqarz\w*|nasiya\w*|hisob\w*|xizmat\w*"
    r"|olish|bo['ʻ‘’`]yicha|yoki|emas|barcha|kerak)(?!\w)",
    re.I,
)
MIN_UZ_WORDS = 3


# --------------------------------------------------------------------------- URLs


def host_key(url_or_host: str) -> str | None:
    """'https://WWW.Bank.uz/x' or 'www.bank.uz' -> 'bank.uz'; None if not http(s)."""
    s = url_or_host.strip()
    if "://" in s:
        try:
            u = urlsplit(s)
        except ValueError:
            return None
        if u.scheme not in ("http", "https"):
            return None
        s = u.hostname or ""
    s = s.lower().rstrip(".").removeprefix("www.")
    return s if HOST_RE.match(s) else None


def _under(domain: str, roots: Iterable[str]) -> bool:
    return any(domain == r or domain.endswith("." + r) for r in roots)


def is_excluded(domain: str) -> bool:
    """Social network, platform, government, reference or news site."""
    return _under(domain, PLATFORM_DOMAINS | EXCLUDED_DOMAINS)


def normalize_url(base: str, href: str | None) -> str | None:
    href = (href or "").strip()
    if not href or href.startswith(("#", "mailto:", "tel:", "javascript:", "data:")):
        return None
    try:
        u = urlsplit(urljoin(base, href))
        port = u.port
    except ValueError:
        return None
    if u.scheme not in ("http", "https") or not u.hostname:
        return None
    netloc = u.hostname.lower() + (f":{port}" if port else "")
    query = "&".join(
        p
        for p in u.query.split("&")
        if p and not p.lower().startswith(("utm_", "fbclid=", "gclid=", "yclid="))
    )
    return urlunsplit((u.scheme, netloc, u.path or "/", query, ""))


def filter_links(links: Iterable[str]) -> list[str]:
    """External links worth crawling: normalized, http(s), not social / excluded, unique."""
    out: list[str] = []
    for link in links:
        url = normalize_url(link, link)
        if url is None or SKIP_EXT.search(urlsplit(url).path):
            continue
        d = host_key(url)
        if d is None or is_excluded(d) or url in out:
            continue
        out.append(url)
    return out


def has_priority_word(url: str) -> bool:
    low = url.lower()
    return any(w in low for w in PRIORITY_WORDS)


def url_priority(url: str, depth: int, base: float = 1.0) -> float:
    """Higher is crawled first: priority words first, then shallower pages, then shorter URLs."""
    score = base / (depth + 1)
    if has_priority_word(url):
        score += 2.0
    return round(score - min(len(url), 200) / 10_000, 4)


def looks_uz_ru(text: str) -> bool:
    return bool(CYR_RE.search(text) or UZ_LAT_RE.search(text))


def root_url(domain: str) -> str:
    return f"https://{domain}/"


# --------------------------------------------------------------------------- pages


@dataclass
class Page:
    url: str
    final_url: str
    html: str
    title: str
    main_text: str
    anchors: dict[str, str]  # url -> link text
    is_ad: bool
    sphere: str | None
    matched: list[str]
    uz_signals: list[str] = field(default_factory=list)
    body_chars: int = 0  # main text length without the title


def needs_browser(status: str, page: Page | None) -> bool:
    """httpx result that the headless browser should retry: 403 or almost no text."""
    if status == "http_403":
        return True
    return status == "ok" and page is not None and page.body_chars < JS_MIN_CHARS


def parse_page(html: str, base_url: str) -> tuple[str, dict[str, str]]:
    """(title, anchors)."""
    tree = LexborHTMLParser(html)
    base_node = tree.css_first("base[href]")
    if base_node is not None:
        base_url = normalize_url(base_url, base_node.attributes.get("href")) or base_url
    title_node = tree.css_first("title")
    title = " ".join(title_node.text().split()) if title_node else ""
    anchors: dict[str, str] = {}
    for a in tree.css("a[href]"):
        u = normalize_url(base_url, a.attributes.get("href"))
        if u and u not in anchors:
            anchors[u] = " ".join(a.text().split())[:200]
            if len(anchors) >= MAX_LINKS:
                break
    return title, anchors


def detect_site(
    text: str, links: Iterable[str] = ()
) -> tuple[bool, str | None, list[str]]:
    """Telegram detector + news filter: news words without a strong sign -> not an ad."""
    is_ad, sphere, matched = detect(text, links)
    if is_ad and not (_STRONG_LABELS & set(matched)) and NEWS_RE.search(text):
        return False, None, []
    return is_ad, sphere, matched


def visible_text(html: str) -> str:
    """Whole visible text of the page (with header and footer: phones live there)."""
    tree = LexborHTMLParser(html)
    tree.strip_tags(["script", "style", "noscript", "svg", "template", "iframe"])
    body = tree.body
    return " ".join((body.text(separator=" ") if body else "").split())[:MAX_TEXT]


def uz_signals(text: str) -> list[str]:
    """Distinct signs that a page is about Uzbekistan."""
    found: list[str] = []
    if MONEY_RE.search(text):
        found.append("сум")
    if PHONE_RE.search(text):
        found.append("+998")
    if CITY_RE.search(text):
        found.append("Ташкент")
    uz_words = {m.group(1).lower() for m in UZ_WORDS_RE.finditer(text)}
    if UZ_CYR_LETTERS_RE.search(text) or len(uz_words) >= MIN_UZ_WORDS:
        found.append("узбекский текст")
    return found


def is_geo_relevant(host: str, signals: list[str], host_approved: bool = False) -> bool:
    """.uz is always kept; another domain is kept as a whole once at least one of its
    pages has 2+ Uzbek signs (`host_approved`)."""
    return host.endswith(".uz") or host_approved or len(signals) >= MIN_UZ_SIGNALS


def build_page(url: str, final_url: str, html: str) -> Page:
    title, anchors = parse_page(html, final_url)
    # Detector only on the main text: trafilatura drops menus, footers and banners.
    main = (
        trafilatura.extract(
            html, url=final_url, include_comments=False, include_tables=True
        )
        or ""
    )[:MAX_TEXT]
    text = f"{title}\n{main}".strip()
    is_ad, sphere, matched = detect_site(text) if main else (False, None, [])
    signals = uz_signals(f"{title} {visible_text(html)}")
    return Page(
        url, final_url, html, title, text, anchors, is_ad, sphere, matched, signals,
        len(main.strip()),
    )  # fmt: skip


# --------------------------------------------------------------------------- fetching


@dataclass
class FetchResult:
    frontier_id: str
    url: str
    depth: int
    status: str  # ok | robots | not_html | http_<code> | error
    page: Page | None = None
    error: str | None = None


@dataclass
class HostJob:
    host: str
    items: list[tuple[str, str, int]] = field(default_factory=list)  # (id, url, depth)


async def _wait_slot(r: aioredis.Redis, host: str, delay: float) -> None:
    """One request per `delay` seconds per host across all workers."""
    key = f"rl:web:{host}"
    while True:
        if await r.set(key, "1", nx=True, px=max(1, int(delay * 1000))):
            return
        ttl = await r.pttl(key)
        await asyncio.sleep(max(ttl, 50) / 1000)


async def _robots(
    client: httpx.AsyncClient, r: aioredis.Redis, host: str
) -> RobotFileParser | None | str:
    """Parser; None if no robots.txt (all allowed); 'deny' if the server is down."""
    key = f"robots:{host}"
    cached = await r.get(key)
    if cached is None:
        await _wait_slot(r, host, DOMAIN_DELAY)
        try:
            resp = await client.get(f"https://{host}/robots.txt")
        except httpx.HTTPError:
            return "deny"
        if resp.status_code >= 500:
            return "deny"
        ok = resp.status_code < 400 and "html" not in resp.headers.get(
            "content-type", ""
        )
        cached = resp.text[:200_000] if ok else ""
        await r.set(key, cached, ex=ROBOTS_TTL)
    if not cached:
        return None
    rp = RobotFileParser()
    rp.parse(str(cached).splitlines())
    return rp


async def fetch_html(client: httpx.AsyncClient, url: str) -> tuple[str, str, str]:
    """(status, final_url, html)."""
    try:
        async with client.stream("GET", url) as resp:
            if resp.status_code >= 400:
                return f"http_{resp.status_code}", url, ""
            if "html" not in resp.headers.get("content-type", "").lower():
                return "not_html", str(resp.url), ""
            body = bytearray()
            async for chunk in resp.aiter_bytes():
                body += chunk
                if len(body) > MAX_BYTES:
                    break
            html = bytes(body).decode(
                resp.charset_encoding or "utf-8", errors="replace"
            )
            return "ok", str(resp.url), html
    except (httpx.HTTPError, LookupError) as e:
        return f"error:{type(e).__name__}", url, ""


async def _crawl_host(
    job: HostJob, client: httpx.AsyncClient, r: aioredis.Redis
) -> list[FetchResult]:
    out: list[FetchResult] = []
    robots = await _robots(client, r, job.host)
    if robots == "deny":
        return [
            FetchResult(fid, url, depth, "error", error="robots.txt unavailable")
            for fid, url, depth in job.items
        ]
    delay = DOMAIN_DELAY
    if isinstance(robots, RobotFileParser):
        delay = min(
            max(DOMAIN_DELAY, float(robots.crawl_delay(UA_TOKEN) or 0)), MAX_CRAWL_DELAY
        )
    for fid, url, depth in job.items:
        if isinstance(robots, RobotFileParser) and not robots.can_fetch(UA_TOKEN, url):
            out.append(FetchResult(fid, url, depth, "robots"))
            continue
        await _wait_slot(r, job.host, delay)
        status, final_url, html = await fetch_html(client, url)
        if status.startswith("error:"):
            out.append(FetchResult(fid, url, depth, "error", error=status[6:]))
            continue
        if status != "ok":
            out.append(FetchResult(fid, url, depth, status))
            continue
        try:
            page = await asyncio.to_thread(build_page, url, final_url, html)
        except Exception as e:  # broken HTML must not stop the batch
            out.append(FetchResult(fid, url, depth, "error", error=repr(e)[:200]))
            continue
        out.append(FetchResult(fid, url, depth, "ok", page=page))
    return out


async def crawl_hosts(jobs: list[HostJob]) -> list[FetchResult]:
    """Crawl hosts in parallel (CONCURRENCY at a time), each host sequentially."""
    sem = asyncio.Semaphore(CONCURRENCY)
    r = aioredis.Redis.from_url(settings.REDIS_URL, decode_responses=True)
    limits = httpx.Limits(max_connections=CONCURRENCY * 2)
    try:
        async with httpx.AsyncClient(
            timeout=TIMEOUT, headers=HEADERS, follow_redirects=True, limits=limits
        ) as client:

            async def guarded(job: HostJob) -> list[FetchResult]:
                async with sem:
                    return await _crawl_host(job, client, r)

            parts = await asyncio.gather(*(guarded(j) for j in jobs))
    finally:
        await r.aclose()
    return [x for part in parts for x in part]
