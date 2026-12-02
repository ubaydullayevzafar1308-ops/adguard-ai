"""Snowball-краулер публичных Telegram-каналов (t.me/s/<name>) с детектором финансовой рекламы.

Запуск из корня репозитория:
    crawler/.venv/bin/python crawler/tg_snowball.py --max-channels 200
    crawler/.venv/bin/python crawler/tg_snowball.py --loop
    crawler/.venv/bin/python crawler/tg_snowball.py --export ads.csv
"""

import argparse
import csv
import re
import signal
import sqlite3
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

import httpx
from selectolax.lexbor import LexborHTMLParser

from detector import detect, host_key, is_excluded

ROOT = Path(__file__).resolve().parent.parent
SEEDS = ROOT / "crawler" / "seeds.txt"
DB = ROOT / "data" / "crawl.db"

TIMEOUT = 20
PAUSE_MIN = 3.0
PAUSE_MAX = 30.0
WAIT_429 = 60
SPEEDUP_AFTER = 50
HISTORY_PAGES = 3
MAX_DEPTH = 3
AD_INTERVAL = 2 * 3600
NO_AD_INTERVAL = 24 * 3600
NO_PREVIEW_INTERVAL = 7 * 24 * 3600
STATS_EVERY = 20
OWN_SITE_POSTS = 200  # по скольким последним постам канала определять его собственный сайт

MENTION_RE = re.compile(r"(?<![\w.@])@([a-zA-Z]\w{4,31})", re.ASCII)
TME_RE = re.compile(r"^https?://(?:www\.)?(?:t|telegram)\.me/([^/?#]+)", re.I)
NAME_RE = re.compile(r"^[a-zA-Z]\w{4,31}$", re.ASCII)
SKIP_NAMES = {"joinchat", "s", "share", "proxy", "addstickers",
              "c", "iv", "addlist", "addemoji", "socks", "setlanguage", "boost"}


def norm_name(raw):
    """Имя канала из '@name', 'name' или 't.me/name/...' → 'name' в нижнем регистре, иначе None."""
    raw = raw.strip()
    m = TME_RE.match(raw)
    if m:
        raw = m.group(1)
    raw = raw.lstrip("@")
    if not NAME_RE.match(raw):
        return None
    name = raw.lower()
    if name in SKIP_NAMES or name.endswith("bot"):
        return None
    return name


def db_connect():
    DB.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB, timeout=60)
    con.execute("PRAGMA journal_mode=WAL")  # база общая с site_crawler.py и ct_watch.py
    con.executescript("""
        CREATE TABLE IF NOT EXISTS channels(
            name TEXT PRIMARY KEY,
            depth INTEGER NOT NULL,
            discovered_from TEXT,
            status TEXT NOT NULL DEFAULT 'new',
            hits INTEGER NOT NULL DEFAULT 0,
            misses INTEGER NOT NULL DEFAULT 0,
            last_seen_id INTEGER NOT NULL DEFAULT 0,
            next_fetch_at REAL NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS posts(
            id TEXT PRIMARY KEY,
            channel TEXT NOT NULL,
            text TEXT,
            date TEXT,
            links TEXT,
            forwarded_from TEXT,
            is_ad INTEGER NOT NULL DEFAULT 0,
            matched TEXT,
            fetched_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS domains(
            domain TEXT PRIMARY KEY,
            first_seen_post TEXT NOT NULL,
            count INTEGER NOT NULL DEFAULT 1,
            source TEXT NOT NULL DEFAULT 'telegram'
        );
        CREATE INDEX IF NOT EXISTS channels_next ON channels(next_fetch_at);
        CREATE INDEX IF NOT EXISTS posts_channel ON posts(channel);
    """)
    if "source" not in {r[1] for r in con.execute("PRAGMA table_info(domains)")}:
        con.execute("ALTER TABLE domains ADD COLUMN source TEXT NOT NULL DEFAULT 'telegram'")
    return con


def load_seeds(con):
    if not SEEDS.exists():
        return 0
    n = 0
    for line in SEEDS.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        name = norm_name(line)
        if not name:
            print(f"сид пропущен: {line.strip()!r}")
            continue
        con.execute(
            "INSERT INTO channels(name, depth) VALUES(?, 0) "
            "ON CONFLICT(name) DO UPDATE SET depth=0, discovered_from=NULL",
            (name,),
        )
        n += 1
    con.commit()
    return n


class Pacer:
    """Пауза между запросами: ×2 после 429 (до 30с), ×0.8 после 50 успешных подряд (до 3с)."""

    def __init__(self):
        self.pause = PAUSE_MIN
        self.streak = 0
        self.last = None

    def get(self, client, url):
        for _ in range(3):
            if self.last is not None:
                wait = self.last + self.pause - time.monotonic()
                if wait > 0:
                    time.sleep(wait)
            r = client.get(url)
            self.last = time.monotonic()
            if r.status_code == 429:
                ra = r.headers.get("Retry-After", "").strip()
                wait = int(ra) if ra.isdigit() else WAIT_429
                self.streak = 0
                self.pause = min(self.pause * 2, PAUSE_MAX)
                print(f"  429, жду {wait}с, пауза теперь {self.pause:.1f}с")
                time.sleep(wait)
                self.last = time.monotonic()
                continue
            self.streak += 1
            if self.streak >= SPEEDUP_AFTER:
                self.streak = 0
                self.pause = max(self.pause * 0.8, PAUSE_MIN)
            return r
        raise RuntimeError("429 три раза подряд")


def fetch_posts(pacer, client, name, pages):
    """Посты с первых `pages` страниц t.me/s/<name> (листая ?before=); None — у канала нет веб-превью."""
    posts = {}
    before = None
    for _ in range(pages):
        url = f"https://t.me/s/{name}" + (f"?before={before}" if before else "")
        r = pacer.get(client, url)
        if r.status_code in (301, 302, 404):
            return None if before is None else list(posts.values())
        r.raise_for_status()
        page = [p for p in parse(r.text, name) if p["num"] not in posts]
        if not page:
            break
        for p in page:
            posts[p["num"]] = p
        before = min(p["num"] for p in page)
        if before <= 1:
            break
    return list(posts.values())


def parse(html, channel):
    tree = LexborHTMLParser(html)
    posts = []
    for msg in tree.css("div.tgme_widget_message"):
        data_post = msg.attributes.get("data-post") or ""
        try:
            num = int(data_post.rsplit("/", 1)[1])
        except (IndexError, ValueError):
            continue
        text_node = msg.css_first(".tgme_widget_message_text")
        text = text_node.text(separator="\n").strip() if text_node else ""
        time_node = msg.css_first("time[datetime]")
        date = time_node.attributes.get("datetime") if time_node else None

        fwd = None
        fwd_node = msg.css_first(".tgme_widget_message_forwarded_from_name")
        if fwd_node is not None:
            a = fwd_node if fwd_node.tag == "a" else fwd_node.css_first("a[href]")
            if a is not None:
                fwd = a.attributes.get("href")

        links = []
        for a in msg.css("a[href]"):
            href = a.attributes.get("href")
            if not href or href in links or href == fwd:
                continue
            m = TME_RE.match(href)
            if m and m.group(1).lower() == channel:  # ссылки канала на самого себя (автор, дата поста)
                continue
            links.append(href)

        posts.append({"num": num, "text": text, "date": date, "links": links, "fwd": fwd})
    return posts


def external_domains(links):
    """Домены внешних ссылок без соцсетей и площадок."""
    out = []
    for href in links:
        d = host_key(href)
        if d and not is_excluded(d) and d not in out:
            out.append(d)
    return out


def own_domains(con, channel):
    """Собственный сайт канала: домены, которые встречаются больше чем в половине его постов."""
    rows = con.execute("SELECT links FROM posts WHERE channel = ? ORDER BY rowid DESC LIMIT ?",
                       (channel, OWN_SITE_POSTS)).fetchall()
    counts = Counter()
    for (links,) in rows:
        counts.update(external_domains((links or "").split("\n")))
    return {d for d, c in counts.items() if c > len(rows) / 2}


def save_domains(con, channel, ad_posts):
    """Внешние домены рекламных постов → domains, кроме собственного сайта канала."""
    own = own_domains(con, channel)
    for d in own:  # сайт мог попасть в domains раньше, пока постов канала было мало
        con.execute("DELETE FROM domains WHERE domain = ? AND source = 'telegram' AND first_seen_post LIKE ?",
                    (d, f"{channel}/%"))
    for post_id, links in ad_posts:
        for d in external_domains(links):
            if d not in own:
                con.execute("INSERT INTO domains(domain, first_seen_post, count, source) VALUES(?,?,1,'telegram') "
                            "ON CONFLICT(domain) DO UPDATE SET count = count + 1", (d, post_id))


def cleanup_domains(con):
    """Убрать из domains исключённые домены и собственные сайты каналов, сохранённые старыми версиями."""
    own_cache = {}
    removed = 0
    for domain, first in con.execute("SELECT domain, first_seen_post FROM domains WHERE source = 'telegram'").fetchall():
        channel = first.split("/", 1)[0]
        if channel not in own_cache:
            own_cache[channel] = own_domains(con, channel)
        if is_excluded(domain) or domain in own_cache[channel]:
            con.execute("DELETE FROM domains WHERE domain = ?", (domain,))
            removed += 1
    con.commit()
    return removed


def discover(post):
    found = set()
    if post["fwd"]:
        found.add(norm_name(post["fwd"]))
    for m in MENTION_RE.finditer(post["text"]):
        found.add(norm_name(m.group(1)))
    for href in post["links"]:
        if TME_RE.match(href):
            found.add(norm_name(href))
    found.discard(None)
    return found


def process(con, pacer, client, name, depth, last_seen_id):
    first_visit = last_seen_id == 0
    fetched = fetch_posts(pacer, client, name, HISTORY_PAGES if first_visit else 1)
    now = time.time()
    if fetched is None:
        con.execute("UPDATE channels SET status='no_preview', next_fetch_at=? WHERE name=?",
                    (now + NO_PREVIEW_INTERVAL, name))
        con.commit()
        return "нет превью"

    posts = sorted((p for p in fetched if p["num"] > last_seen_id), key=lambda p: p["num"])
    ads = 0
    new_channels = 0
    ad_posts = []
    for p in posts:
        post_id = f"{name}/{p['num']}"
        is_ad, matched = detect(p["text"], p["links"])
        cur = con.execute(
            "INSERT OR IGNORE INTO posts(id, channel, text, date, links, forwarded_from, is_ad, matched, fetched_at) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            (post_id, name, p["text"], p["date"], "\n".join(p["links"]), p["fwd"], is_ad, matched, now),
        )
        ads += is_ad
        if is_ad and cur.rowcount:
            ad_posts.append((post_id, p["links"]))
        if depth + 1 <= MAX_DEPTH:
            for other in discover(p) - {name}:
                cur = con.execute("INSERT OR IGNORE INTO channels(name, depth, discovered_from) VALUES(?,?,?)",
                                  (other, depth + 1, name))
                new_channels += cur.rowcount

    if ad_posts:
        save_domains(con, name, ad_posts)
    max_id = max([p["num"] for p in posts], default=last_seen_id)
    con.execute(
        "UPDATE channels SET status='ok', last_seen_id=?, hits=hits+?, misses=misses+?, next_fetch_at=? WHERE name=?",
        (max_id, 1 if ads else 0, 0 if ads else 1, now + (AD_INTERVAL if ads else NO_AD_INTERVAL), name),
    )
    con.commit()
    history = " (с историей)" if first_visit else ""
    return f"новых постов {len(posts)}{history}, реклама {ads}, новых каналов {new_channels}"


def print_stats(con, pacer=None):
    q = lambda sql: con.execute(sql).fetchone()[0]
    total = q("SELECT COUNT(*) FROM channels")
    found = q("SELECT COUNT(*) FROM channels WHERE depth > 0")
    posts = q("SELECT COUNT(*) FROM posts")
    ads = q("SELECT COUNT(*) FROM posts WHERE is_ad = 1")
    ads_found = q("SELECT COUNT(*) FROM posts p JOIN channels c ON c.name = p.channel "
                  "WHERE p.is_ad = 1 AND c.depth > 0")
    domains = q("SELECT COUNT(*) FROM domains WHERE source = 'telegram'")
    share = f"{100 * ads_found / ads:.1f}%" if ads else "—"
    pause = f" | пауза: {pacer.pause:.1f}с" if pacer else ""
    print(f"=== каналов: {total} | найдено системой: {found} | постов: {posts} | рекламы: {ads} "
          f"| доля рекламы из найденных системой: {share} ({ads_found}/{ads}) | доменов: {domains}{pause}")


def export(con, path):
    rows = con.execute("SELECT channel, text, date, matched FROM posts WHERE is_ad = 1 ORDER BY date DESC").fetchall()
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["channel", "text", "date", "matched"])
        w.writerows(rows)
    print(f"выгружено {len(rows)} рекламных постов в {path}")


def crawl(con, max_channels, loop):
    seeds = load_seeds(con)
    print(f"сидов загружено: {seeds}")
    removed = cleanup_domains(con)
    if removed:
        print(f"из domains убрано исключённых доменов и собственных сайтов каналов: {removed}")
    headers = {"User-Agent": "Mozilla/5.0 (compatible; tg-snowball/1.0)"}
    pacer = Pacer()
    done = 0
    try:
        with httpx.Client(timeout=TIMEOUT, headers=headers, follow_redirects=False) as client:
            while loop or done < max_channels:
                row = con.execute(
                    "SELECT name, depth, last_seen_id FROM channels WHERE next_fetch_at <= ? "
                    "ORDER BY next_fetch_at, depth LIMIT 1", (time.time(),)
                ).fetchone()
                if row is None:
                    nxt = con.execute("SELECT MIN(next_fetch_at) FROM channels").fetchone()[0]
                    if not loop or nxt is None:
                        print("нет каналов, которым пора на обход")
                        break
                    wait = max(1.0, nxt - time.time())
                    print(f"сплю {wait / 60:.0f} мин, до {datetime.fromtimestamp(nxt):%Y-%m-%d %H:%M}")
                    time.sleep(wait)
                    continue
                name, depth, last_seen_id = row
                try:
                    result = process(con, pacer, client, name, depth, last_seen_id)
                except (httpx.HTTPError, RuntimeError) as e:
                    con.rollback()
                    con.execute("UPDATE channels SET status='error', next_fetch_at=? WHERE name=?",
                                (time.time() + NO_AD_INTERVAL, name))
                    con.commit()
                    result = f"ошибка: {e}"
                done += 1
                progress = f"{done}" if loop else f"{done}/{max_channels}"
                print(f"[{progress}] {name} (depth {depth}): {result}")
                if done % STATS_EVERY == 0:
                    print_stats(con, pacer)
    except KeyboardInterrupt:
        con.rollback()  # недообработанный канал не сохраняем, он будет обойдён заново
        print("\nостановлено по Ctrl+C")
    print_stats(con, pacer)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--max-channels", type=int, default=200,
                    help="сколько каналов обойти за запуск (с --loop не действует)")
    ap.add_argument("--loop", action="store_true",
                    help="не завершаться: спать до ближайшего next_fetch_at и продолжать; выход по Ctrl+C")
    ap.add_argument("--export", metavar="FILE", help="выгрузить рекламу в CSV и выйти")
    args = ap.parse_args()
    # Фоновый запуск из sh-скрипта наследует «игнорировать SIGINT»: возвращаем Ctrl+C / pkill -INT.
    signal.signal(signal.SIGINT, signal.default_int_handler)
    con = db_connect()
    try:
        if args.export:
            export(con, args.export)
        else:
            crawl(con, args.max_channels, args.loop)
    finally:
        con.close()


if __name__ == "__main__":
    main()
