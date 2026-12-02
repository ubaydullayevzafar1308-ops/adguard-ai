"""Краулер сайтов: обходит домены из crawler/seeds_sites.txt и таблицы domains, ищет финансовую рекламу.

Соблюдает robots.txt, на один домен — не чаще 1 запроса в 3 с, до 10 доменов параллельно,
глубина 2 внутри домена, максимум 30 страниц на домен. Страницы с kredit/credit/zaym/... в URL — первыми.

Запуск из корня репозитория:
    crawler/.venv/bin/python crawler/site_crawler.py --max-pages 300
    crawler/.venv/bin/python crawler/site_crawler.py --loop
    crawler/.venv/bin/python crawler/site_crawler.py --export site_ads.csv
"""

import argparse
import asyncio
import csv
import hashlib
import re
import signal
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser

import httpx
import trafilatura
from selectolax.lexbor import LexborHTMLParser

from detector import detect, host_key, is_excluded

ROOT = Path(__file__).resolve().parent.parent
SEEDS = ROOT / "crawler" / "seeds_sites.txt"
DB = ROOT / "data" / "crawl.db"

UA_TOKEN = "uz-fin-ads-research-bot"
USER_AGENT = f"{UA_TOKEN}/1.0 (non-commercial research crawler; obeys robots.txt)"
TIMEOUT = 20
DOMAIN_DELAY = 3.0
CONCURRENCY = 10
MAX_DEPTH = 2
MAX_PAGES_PER_DOMAIN = 30
FRONTIER_PER_DOMAIN = 300  # сколько URL держать в очереди одного домена (слова-приоритеты проходят всегда)
MAX_BYTES = 3_000_000
MAX_TEXT = 50_000
AD_REFETCH = 24 * 3600
REFETCH = 7 * 24 * 3600
ERROR_RETRY = 24 * 3600
LOOP_CHECK = 600  # в --loop заглядывать в domains не реже раза в 10 минут: туда пишут tg_snowball и ct_watch
STATS_EVERY = 20

PRIORITY_WORDS = ("kredit", "credit", "zaym", "qarz", "nasiya", "aksiya", "tarif", "foiz", "loan")
SKIP_EXT = re.compile(
    r"\.(pdf|jpe?g|png|gif|webp|svg|ico|bmp|zip|rar|7z|gz|docx?|xlsx?|pptx?|mp[34]|avi|mov|webm|apk|exe|dmg"
    r"|css|js|xml|json|rss|woff2?|ttf|eot)$",
    re.I,
)
# Текст ссылки на узбекском или русском: кириллица, oʻ/gʻ или частые узбекские слова.
CYR_RE = re.compile(r"[а-яёўқғҳ]", re.I)
UZ_LAT_RE = re.compile(
    r"(?<!\w)[og][ʻ‘'’`]|(?<!\w)(va|uchun|bilan|haqida|xizmat\w*|batafsil|yangilik\w*|ariza|onlayn"
    r"|to['ʻ‘’`]lov\w*|kredit\w*|omonat\w*|karta\w*)(?!\w)",
    re.I,
)
# Порядок доменов: сиды, из рекламы в Telegram, найденные на сайтах, из сертификатов (там много иностранных).
SOURCE_ORDER = "CASE d.source WHEN 'seed' THEN 0 WHEN 'telegram' THEN 1 WHEN 'site' THEN 2 WHEN 'ct' THEN 3 ELSE 4 END"
PASS_DOMAINS = 50  # доменов за проход: новые домены из Telegram и с сайтов не ждут, пока пройдут все из CT


def db_connect():
    DB.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB, timeout=60)
    con.execute("PRAGMA journal_mode=WAL")  # база общая с tg_snowball.py и ct_watch.py
    con.executescript("""
        CREATE TABLE IF NOT EXISTS domains(
            domain TEXT PRIMARY KEY,
            first_seen_post TEXT NOT NULL,
            count INTEGER NOT NULL DEFAULT 1,
            source TEXT NOT NULL DEFAULT 'telegram'
        );
        CREATE TABLE IF NOT EXISTS pages(
            url TEXT PRIMARY KEY,
            domain TEXT NOT NULL,
            depth INTEGER NOT NULL,
            status TEXT NOT NULL,
            fetched_at REAL NOT NULL,
            text TEXT,
            title TEXT,
            links TEXT,
            images TEXT,
            is_ad INTEGER NOT NULL DEFAULT 0,
            matched TEXT,
            content_hash TEXT
        );
        CREATE TABLE IF NOT EXISTS site_frontier(
            url TEXT PRIMARY KEY,
            domain TEXT NOT NULL,
            depth INTEGER NOT NULL,
            next_fetch_at REAL NOT NULL DEFAULT 0,
            discovered_from TEXT
        );
        CREATE INDEX IF NOT EXISTS pages_domain ON pages(domain);
        CREATE INDEX IF NOT EXISTS pages_hash ON pages(domain, content_hash);
        CREATE INDEX IF NOT EXISTS frontier_domain ON site_frontier(domain, next_fetch_at);
    """)
    if "source" not in {r[1] for r in con.execute("PRAGMA table_info(domains)")}:
        con.execute("ALTER TABLE domains ADD COLUMN source TEXT NOT NULL DEFAULT 'telegram'")
    return con


def load_seeds(con):
    n = 0
    if SEEDS.exists():
        for line in SEEDS.read_text(encoding="utf-8").splitlines():
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            d = host_key(line if "://" in line else line.strip().split("/")[0])
            if not d:
                print(f"сид пропущен: {line.strip()!r}")
                continue
            con.execute("INSERT OR IGNORE INTO domains(domain, first_seen_post, count, source) "
                        "VALUES(?, 'seeds_sites.txt', 1, 'seed')", (d,))
            n += 1
    con.commit()
    return n


def cleanup_excluded(con):
    """Убрать исключённые домены (госсайты, справочники, новостные, соцсети) из domains, очереди и pages."""
    bad = [(d,) for (d,) in con.execute("SELECT domain FROM domains") if is_excluded(d)]
    bad += [(d,) for (d,) in con.execute("SELECT DISTINCT domain FROM site_frontier") if is_excluded(d) and (d,) not in bad]
    for table in ("domains", "site_frontier", "pages"):
        con.executemany(f"DELETE FROM {table} WHERE domain = ?", bad)
    con.commit()
    return len(bad)


def seed_frontier(con):
    """Корень каждого домена из domains, который ещё не обходили, — в очередь."""
    cur = con.execute("""
        INSERT OR IGNORE INTO site_frontier(url, domain, depth, next_fetch_at, discovered_from)
        SELECT 'https://' || domain || '/', domain, 0, 0, source FROM domains
        WHERE domain NOT IN (SELECT DISTINCT domain FROM pages)
    """)
    con.commit()
    return cur.rowcount


def normalize_url(base, href):
    href = (href or "").strip()
    if not href or href.startswith(("#", "mailto:", "tel:", "javascript:", "data:")):
        return None
    try:
        u = urlsplit(urljoin(base, href))
    except ValueError:
        return None
    if u.scheme not in ("http", "https") or not u.hostname:
        return None
    netloc = u.hostname.lower() + (f":{u.port}" if u.port else "")
    query = "&".join(p for p in u.query.split("&") if p and not p.lower().startswith(("utm_", "fbclid=", "gclid=")))
    return urlunsplit((u.scheme, netloc, u.path or "/", query, ""))


def looks_uz_ru(text):
    return bool(CYR_RE.search(text) or UZ_LAT_RE.search(text))


def parse_page(html, base_url):
    tree = LexborHTMLParser(html)
    base_node = tree.css_first("base[href]")
    if base_node is not None:
        base_url = normalize_url(base_url, base_node.attributes.get("href")) or base_url
    title_node = tree.css_first("title")
    title = " ".join(title_node.text().split()) if title_node else ""

    images = []
    for img in tree.css("img"):
        src = img.attributes.get("src") or img.attributes.get("data-src") or ""
        src = normalize_url(base_url, src) or ""
        alt = " ".join((img.attributes.get("alt") or "").split())
        if src or alt:
            images.append((src, alt))

    anchors = {}  # url → текст ссылки
    for a in tree.css("a[href]"):
        u = normalize_url(base_url, a.attributes.get("href"))
        if u and u not in anchors:
            anchors[u] = " ".join(a.text().split())[:200]

    tree.strip_tags(["script", "style", "noscript", "svg", "template", "iframe"])
    body = tree.body
    text = " ".join((body.text(separator=" ") if body else "").split())[:MAX_TEXT]
    return title, text, anchors, images


class Ctx:
    def __init__(self, con, client, budget):
        self.con = con
        self.client = client
        self.budget = budget  # None — без ограничения (--loop)
        self.done = 0

    def take(self):
        if self.budget is None:
            return True
        if self.budget <= 0:
            return False
        self.budget -= 1
        return True


async def get_robots(ctx, domain):
    """RobotFileParser; None — robots.txt нет (всё можно); 'deny' — сервер недоступен (5xx/ошибка)."""
    try:
        r = await ctx.client.get(f"https://{domain}/robots.txt")
    except httpx.HTTPError:
        return "deny"
    if r.status_code >= 500:
        return "deny"
    if r.status_code >= 400 or "html" in r.headers.get("content-type", ""):
        return None
    rp = RobotFileParser()
    rp.parse(r.text.splitlines())
    return rp


async def fetch(client, url):
    try:
        async with client.stream("GET", url) as r:
            if r.status_code >= 400:
                return {"status": f"http_{r.status_code}"}
            if "html" not in r.headers.get("content-type", "").lower():
                return {"status": "not_html"}
            body = bytearray()
            async for chunk in r.aiter_bytes():
                body += chunk
                if len(body) > MAX_BYTES:
                    break
            html = bytes(body).decode(r.charset_encoding or "utf-8", errors="replace")
            return {"status": "ok", "final_url": str(r.url), "html": html}
    except (httpx.HTTPError, LookupError) as e:
        return {"status": "error", "error": type(e).__name__}


def next_url(con, domain):
    """Следующий URL домена к обходу: сначала со словами-приоритетами, затем по глубине."""
    fetched = con.execute("SELECT COUNT(*) FROM pages WHERE domain = ? AND status != 'robots'", (domain,)).fetchone()[0]
    rows = con.execute(
        "SELECT f.url, f.depth, p.url IS NOT NULL FROM site_frontier f LEFT JOIN pages p ON p.url = f.url "
        "WHERE f.domain = ? AND f.next_fetch_at <= ?", (domain, time.time())
    ).fetchall()
    if fetched >= MAX_PAGES_PER_DOMAIN:
        new = [(u,) for u, _, seen in rows if not seen]
        if new:  # лимит домена исчерпан: новые URL уже никогда не будут скачаны
            con.executemany("DELETE FROM site_frontier WHERE url = ?", new)
            con.commit()
        rows = [r for r in rows if r[2]]
    if not rows:
        return None
    url, depth, _ = min(rows, key=lambda r: (not any(w in r[0].lower() for w in PRIORITY_WORDS), r[1], len(r[0])))
    return url, depth


def save_page(con, domain, url, depth, res):
    """Записать результат в pages, обновить очередь, добавить ссылки. Возвращает строку для лога."""
    now = time.time()
    if res["status"] != "ok":
        con.execute(
            "INSERT INTO pages(url, domain, depth, status, fetched_at) VALUES(?,?,?,?,?) "
            "ON CONFLICT(url) DO UPDATE SET status = excluded.status, fetched_at = excluded.fetched_at",
            (url, domain, depth, res["status"], now),
        )
        if res["status"] in ("not_html", "robots", "http_404", "http_410"):
            con.execute("DELETE FROM site_frontier WHERE url = ?", (url,))
        else:
            con.execute("UPDATE site_frontier SET next_fetch_at = ? WHERE url = ?", (now + ERROR_RETRY, url))
        con.commit()
        return res["status"] + (f" ({res['error']})" if res.get("error") else "")

    final_url = res["final_url"]
    title, text, anchors, images = parse_page(res["html"], final_url)
    links = list(anchors)
    # Детектор и признаки новости — только по основному тексту: меню, подвал и баннеры отбрасывает trafilatura.
    main = trafilatura.extract(res["html"], url=final_url, include_comments=False, include_tables=True) or ""
    is_ad, matched = detect(f"{title}\n{main}") if main else (0, "")
    content_hash = hashlib.sha256(text.encode()).hexdigest()
    dup = con.execute("SELECT 1 FROM pages WHERE domain = ? AND content_hash = ? AND url != ? AND status = 'ok' LIMIT 1",
                      (domain, content_hash, url)).fetchone()
    status = "dup" if dup else "ok"
    if dup:
        is_ad, matched = 0, ""  # реклама уже посчитана на странице-оригинале
    con.execute(
        "INSERT INTO pages(url, domain, depth, status, fetched_at, text, title, links, images, is_ad, matched, content_hash) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(url) DO UPDATE SET status = excluded.status, "
        "fetched_at = excluded.fetched_at, text = excluded.text, title = excluded.title, links = excluded.links, "
        "images = excluded.images, is_ad = excluded.is_ad, matched = excluded.matched, content_hash = excluded.content_hash",
        (url, domain, depth, status, now, main[:MAX_TEXT], title, "\n".join(links),
         "\n".join(f"{src}\t{alt}" for src, alt in images), is_ad, matched, content_hash),
    )
    con.execute("UPDATE site_frontier SET next_fetch_at = ? WHERE url = ?", (now + (AD_REFETCH if is_ad else REFETCH), url))

    internal_hosts = {domain, host_key(final_url)}
    queued = con.execute("SELECT COUNT(*) FROM site_frontier WHERE domain = ?", (domain,)).fetchone()[0]
    new_urls = new_domains = 0
    for link, anchor in anchors.items():
        d = host_key(link)
        if not d:
            continue
        if d in internal_hosts:
            if status != "ok" or depth + 1 > MAX_DEPTH or SKIP_EXT.search(urlsplit(link).path):
                continue
            priority = any(w in link.lower() for w in PRIORITY_WORDS)
            if queued >= FRONTIER_PER_DOMAIN and not priority:
                continue
            if con.execute("SELECT 1 FROM pages WHERE url = ?", (link,)).fetchone():
                continue
            cur = con.execute("INSERT OR IGNORE INTO site_frontier(url, domain, depth, next_fetch_at, discovered_from) "
                              "VALUES(?,?,?,0,?)", (link, domain, depth + 1, url))
            queued += cur.rowcount
            new_urls += cur.rowcount
        elif not is_excluded(d) and (d.endswith(".uz") or looks_uz_ru(anchor)):
            cur = con.execute("INSERT OR IGNORE INTO domains(domain, first_seen_post, count, source) VALUES(?,?,1,'site')",
                              (d, url))
            new_domains += cur.rowcount
    con.commit()
    ad = f" РЕКЛАМА [{matched}]" if is_ad else ""
    return f"{status}, ссылок в очередь {new_urls}, новых доменов {new_domains}{ad}"


async def crawl_domain(ctx, domain):
    con = ctx.con
    if not ctx.take():
        return
    robots = await get_robots(ctx, domain)
    last = time.monotonic()
    if robots == "deny":
        con.execute("UPDATE site_frontier SET next_fetch_at = ? WHERE domain = ? AND next_fetch_at <= ?",
                    (time.time() + ERROR_RETRY, domain, time.time()))
        con.commit()
        print(f"  {domain}: robots.txt недоступен, отложен на сутки")
        return
    delay = DOMAIN_DELAY
    if robots is not None:
        delay = max(DOMAIN_DELAY, float(robots.crawl_delay(UA_TOKEN) or 0))

    while True:
        item = next_url(con, domain)
        if item is None:
            return
        url, depth = item
        if robots is not None and not robots.can_fetch(UA_TOKEN, url):
            save_page(con, domain, url, depth, {"status": "robots"})
            continue
        if not ctx.take():
            return
        wait = last + delay - time.monotonic()
        if wait > 0:
            await asyncio.sleep(wait)
        res = await fetch(ctx.client, url)
        last = time.monotonic()
        line = save_page(con, domain, url, depth, res)
        ctx.done += 1
        print(f"[{ctx.done}] {url} (d{depth}): {line}")
        if ctx.done % STATS_EVERY == 0:
            print_stats(con)


async def run(con, max_pages, loop):
    seeds = load_seeds(con)
    print(f"сидов загружено: {seeds}")
    removed = cleanup_excluded(con)
    if removed:
        print(f"убрано исключённых доменов: {removed}")
    headers = {"User-Agent": USER_AGENT, "Accept-Language": "uz,ru;q=0.9,en;q=0.5"}
    limits = httpx.Limits(max_connections=CONCURRENCY * 2)
    async with httpx.AsyncClient(timeout=TIMEOUT, headers=headers, follow_redirects=True, limits=limits) as client:
        ctx = Ctx(con, client, None if loop else max_pages)
        sem = asyncio.Semaphore(CONCURRENCY)

        async def guarded(domain):
            async with sem:
                await crawl_domain(ctx, domain)

        while True:
            added = seed_frontier(con)
            if added:
                print(f"новых доменов в очереди: {added}")
            now = time.time()
            due = [d for (d,) in con.execute(
                f"SELECT f.domain FROM site_frontier f LEFT JOIN domains d ON d.domain = f.domain "
                f"WHERE f.next_fetch_at <= ? GROUP BY f.domain ORDER BY MIN({SOURCE_ORDER}), MIN(f.next_fetch_at) LIMIT ?",
                (now, PASS_DOMAINS))]
            if due and ctx.budget != 0:
                await asyncio.gather(*(guarded(d) for d in due))
                continue
            if not loop:
                print("лимит --max-pages исчерпан" if ctx.budget == 0 else "нет страниц, которым пора на обход")
                break
            nxt = con.execute("SELECT MIN(next_fetch_at) FROM site_frontier").fetchone()[0]
            wait = LOOP_CHECK if nxt is None else min(LOOP_CHECK, max(1.0, nxt - now))
            print(f"сплю {wait / 60:.0f} мин")
            await asyncio.sleep(wait)


def print_stats(con):
    q = lambda sql: con.execute(sql).fetchone()[0]
    crawled = q("SELECT COUNT(DISTINCT domain) FROM pages")
    found = q("SELECT COUNT(DISTINCT p.domain) FROM pages p JOIN domains d ON d.domain = p.domain WHERE d.source != 'seed'")
    pages = q("SELECT COUNT(*) FROM pages WHERE status IN ('ok', 'dup')")
    ads = q("SELECT COUNT(*) FROM pages WHERE is_ad = 1")
    ads_found = q("SELECT COUNT(*) FROM pages p JOIN domains d ON d.domain = p.domain WHERE p.is_ad = 1 AND d.source != 'seed'")
    queued = q("SELECT COUNT(*) FROM site_frontier WHERE next_fetch_at <= CAST(strftime('%s', 'now') AS REAL)")
    known = q("SELECT COUNT(*) FROM domains")
    share = f"{100 * ads_found / ads:.1f}%" if ads else "—"
    print(f"=== доменов обойдено: {crawled} (найдено системой: {found}) | известно доменов: {known} | страниц: {pages} "
          f"| рекламы: {ads} | доля рекламы из найденных системой: {share} ({ads_found}/{ads}) | в очереди: {queued}")


def export(con, path):
    rows = con.execute("SELECT url, domain, title, fetched_at, matched, substr(text, 1, 500) FROM pages "
                       "WHERE is_ad = 1 ORDER BY fetched_at DESC").fetchall()
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["url", "domain", "title", "fetched_at", "matched", "text"])
        for url, domain, title, ts, matched, text in rows:
            w.writerow([url, domain, title, datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds"),
                        matched, text])
    print(f"выгружено {len(rows)} рекламных страниц в {path}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--max-pages", type=int, default=300, help="сколько запросов сделать за запуск (с --loop не действует)")
    ap.add_argument("--loop", action="store_true", help="не завершаться: ждать новых доменов и сроков переобхода; выход по Ctrl+C")
    ap.add_argument("--export", metavar="FILE", help="выгрузить рекламные страницы в CSV и выйти")
    args = ap.parse_args()
    # Фоновый запуск из sh-скрипта наследует «игнорировать SIGINT»: возвращаем Ctrl+C / pkill -INT.
    signal.signal(signal.SIGINT, signal.default_int_handler)
    con = db_connect()
    try:
        if args.export:
            export(con, args.export)
            return
        try:
            asyncio.run(run(con, args.max_pages, args.loop))
        except KeyboardInterrupt:
            con.rollback()
            print("\nостановлено по Ctrl+C")
        print_stats(con)
    finally:
        con.close()


if __name__ == "__main__":
    main()
