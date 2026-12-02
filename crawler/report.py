"""HTML-отчёт по data/crawl.db: Telegram-каналы, сайты, домены и последние рекламные находки.

Запуск из корня репозитория:
    crawler/.venv/bin/python crawler/report.py --out report.html
"""

import argparse
import sqlite3
from datetime import datetime, timezone
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "data" / "crawl.db"
LAST_ADS = 50
SNIPPET = 200

CSS = """
body{font:14px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;margin:24px auto;max-width:1200px;
     padding:0 16px;color:#1f2328;background:#fff}
h1{font-size:22px;margin:0 0 4px}h2{font-size:17px;margin:32px 0 8px}
.muted{color:#656d76}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin:8px 0}
.card{border:1px solid #d0d7de;border-radius:8px;padding:10px 12px}
.card b{display:block;font-size:20px;font-variant-numeric:tabular-nums}
.card span{color:#656d76;font-size:12px}
table{border-collapse:collapse;width:100%;font-size:13px}
th,td{border-bottom:1px solid #eaeef2;padding:5px 8px;text-align:left;vertical-align:top}
th{position:sticky;top:0;background:#f6f8fa;font-weight:600}
td.n{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.scroll{max-height:480px;overflow:auto;border:1px solid #d0d7de;border-radius:8px}
.tag{display:inline-block;padding:0 6px;border-radius:10px;font-size:12px;background:#eaeef2}
.tag.telegram{background:#ddf4ff}.tag.site{background:#dafbe1}.tag.ct{background:#fff8c5}.tag.seed{background:#eaeef2}
a{color:#0969da;text-decoration:none}a:hover{text-decoration:underline}
code{font-size:12px}
"""


def has_table(con, name):
    return con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def one(con, sql, *args):
    return con.execute(sql, args).fetchone()[0] or 0


def iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds")


def share(part, total):
    return f"{100 * part / total:.1f}%" if total else "—"


def cards(items):
    return '<div class="cards">' + "".join(
        f'<div class="card"><b>{escape(str(v))}</b><span>{escape(k)}</span></div>' for k, v in items) + "</div>"


def table(headers, rows, numeric=()):
    head = "".join(f"<th>{escape(h)}</th>" for h in headers)
    body = []
    for row in rows:
        cells = []
        for i, v in enumerate(row):
            cls = ' class="n"' if i in numeric else ""
            cells.append(f"<td{cls}>{v}</td>")
        body.append("<tr>" + "".join(cells) + "</tr>")
    if not body:
        body.append(f'<tr><td colspan="{len(headers)}" class="muted">нет данных</td></tr>')
    return f'<div class="scroll"><table><thead><tr>{head}</tr></thead><tbody>{"".join(body)}</tbody></table></div>'


def link(url, text=None):
    return f'<a href="{escape(url)}" target="_blank" rel="noopener noreferrer">{escape(text or url)}</a>'


def tag(source):
    return f'<span class="tag {escape(source)}">{escape(source)}</span>'


def build(con):
    tg = has_table(con, "channels") and has_table(con, "posts")
    sites = has_table(con, "pages")  # site_crawler.py создаёт pages вместе с domains
    doms = has_table(con, "domains")
    parts = [f'<h1>Финансовая реклама: Telegram и сайты</h1>'
             f'<div class="muted">Сформировано {escape(iso(datetime.now(timezone.utc).timestamp()))} UTC из '
             f'<code>{escape(str(DB.relative_to(ROOT)))}</code></div>']

    # --- Telegram
    if tg:
        ads = one(con, "SELECT COUNT(*) FROM posts WHERE is_ad = 1")
        ads_found = one(con, "SELECT COUNT(*) FROM posts p JOIN channels c ON c.name = p.channel "
                             "WHERE p.is_ad = 1 AND c.depth > 0")
        parts.append("<h2>Telegram</h2>" + cards([
            ("каналов", one(con, "SELECT COUNT(*) FROM channels")),
            ("найдено системой (depth > 0)", one(con, "SELECT COUNT(*) FROM channels WHERE depth > 0")),
            ("постов", one(con, "SELECT COUNT(*) FROM posts")),
            ("рекламы", ads),
            ("доля рекламы из найденных системой", f"{share(ads_found, ads)} ({ads_found}/{ads})"),
        ]))

    # --- Сайты
    if sites:
        src = "JOIN domains d ON d.domain = p.domain AND d.source != 'seed'"
        ads = one(con, "SELECT COUNT(*) FROM pages WHERE is_ad = 1")
        ads_found = one(con, f"SELECT COUNT(*) FROM pages p {src} WHERE p.is_ad = 1")
        parts.append("<h2>Сайты</h2>" + cards([
            ("доменов обойдено", one(con, "SELECT COUNT(DISTINCT domain) FROM pages")),
            ("найдено системой (не из seeds)", one(con, f"SELECT COUNT(DISTINCT p.domain) FROM pages p {src}")),
            ("страниц", one(con, "SELECT COUNT(*) FROM pages WHERE status IN ('ok', 'dup')")),
            ("рекламы", ads),
            ("доля рекламы из найденных системой", f"{share(ads_found, ads)} ({ads_found}/{ads})"),
        ]))

    # --- Последние рекламы
    ad_rows = []
    if tg:
        for channel, pid, date, text, matched in con.execute(
                "SELECT channel, id, date, text, matched FROM posts WHERE is_ad = 1 ORDER BY date DESC LIMIT ?", (LAST_ADS,)):
            ad_rows.append((date or "", tag("telegram") + " " + escape(channel), text, matched,
                            link(f"https://t.me/{pid}", f"t.me/{pid}")))
    if sites:
        for domain, url, ts, title, text, matched in con.execute(
                "SELECT domain, url, fetched_at, title, text, matched FROM pages WHERE is_ad = 1 "
                "ORDER BY fetched_at DESC LIMIT ?", (LAST_ADS,)):
            body = f"{title} — {text}" if title else text
            ad_rows.append((iso(ts), tag("site") + " " + escape(domain), body, matched, link(url)))
    ad_rows.sort(key=lambda r: r[0], reverse=True)
    rows = []
    for date, source, text, matched, href in ad_rows[:LAST_ADS]:
        text = " ".join((text or "").split())
        snippet = escape(text[:SNIPPET]) + ("…" if len(text) > SNIPPET else "")
        rows.append((escape(date.replace("T", " ")[:16]), source, snippet, f"<code>{escape(matched or '')}</code>", href))
    parts.append(f"<h2>Последние {LAST_ADS} реклам</h2>"
                 '<div class="muted">Дата: для Telegram — дата поста, для сайтов — дата обхода (UTC).</div>'
                 + table(["дата", "источник", "текст", "найденные слова", "ссылка"], rows))

    # --- Каналы
    if tg:
        rows = [(escape(name) if status != "ok" else link(f"https://t.me/s/{name}", name), depth,
                 escape(found_from or "сид"), f"{hits} / {misses}", escape(status))
                for name, depth, found_from, hits, misses, status in con.execute(
                    "SELECT name, depth, discovered_from, hits, misses, status FROM channels "
                    "ORDER BY depth, hits DESC, name")]
        parts.append(f"<h2>Каналы ({len(rows)})</h2>"
                     + table(["канал", "глубина", "откуда найден", "hits / misses", "статус"], rows, numeric=(1, 3)))

    # --- Домены
    if doms:
        pages_join = ("LEFT JOIN (SELECT domain, SUM(status IN ('ok','dup')) AS n, SUM(is_ad) AS ads FROM pages "
                      "GROUP BY domain) p ON p.domain = d.domain") if sites else \
                     "LEFT JOIN (SELECT NULL AS domain, NULL AS n, NULL AS ads) p ON 0"
        rows = [(link(f"https://{domain}/", domain), tag(source), n or 0, ads or 0, escape(first or ""))
                for domain, source, n, ads, first in con.execute(
                    f"SELECT d.domain, d.source, p.n, p.ads, d.first_seen_post FROM domains d {pages_join} "
                    "ORDER BY COALESCE(p.ads, 0) DESC, COALESCE(p.n, 0) DESC, d.domain")]
        parts.append(f"<h2>Домены ({len(rows)})</h2>"
                     + table(["домен", "источник", "страниц", "рекламы", "где впервые найден"], rows, numeric=(2, 3)))

    return ("<!DOCTYPE html>\n<html lang=\"ru\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            f"<title>Отчёт краулера</title><style>{CSS}</style></head><body>{''.join(parts)}</body></html>\n")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default="report.html", help="куда записать HTML (по умолчанию report.html)")
    args = ap.parse_args()
    if not DB.exists():
        raise SystemExit(f"нет базы {DB}: сначала запустите tg_snowball.py или site_crawler.py")
    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True, timeout=60)
    try:
        html = build(con)
    finally:
        con.close()
    Path(args.out).write_text(html, encoding="utf-8")
    print(f"отчёт записан в {args.out}")


if __name__ == "__main__":
    main()
