"""Новые сайты из журналов сертификатов (Certificate Transparency, crt.sh) → таблица domains с источником 'ct'.

Ищет сертификаты, в именах которых есть kredit, qarz, zaym, nasiya, mikroqarz, credit, loan;
оставляет домены на .uz или с узбекскими словами (qarz, nasiya, mikroqarz): по kredit/credit/loan crt.sh
отдаёт тысячи иностранных сайтов. Дальше домены обходит site_crawler.py.

Запуск из корня репозитория:
    crawler/.venv/bin/python crawler/ct_watch.py
    crawler/.venv/bin/python crawler/ct_watch.py --loop      # раз в час
"""

import argparse
import signal
import sqlite3
import time
from pathlib import Path

import httpx

from detector import host_key, is_excluded

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "data" / "crawl.db"

WORDS = ["kredit", "qarz", "zaym", "nasiya", "mikroqarz", "credit", "loan"]
UZ_WORDS = ["qarz", "nasiya", "mikroqarz"]
USER_AGENT = "uz-fin-ads-research-bot/1.0 (non-commercial research; Certificate Transparency lookups)"
TIMEOUT = 60
RETRIES = 3
RETRY_PAUSE = 15  # ×номер попытки
QUERY_PAUSE = 5   # между словами, чтобы не нагружать crt.sh
LOOP_EVERY = 3600
# Служебные имена, которые ставит хостинг (cPanel и т.п.): mail.site.uz → site.uz
SERVICE_PREFIXES = ("mail.", "webmail.", "cpanel.", "webdisk.", "autodiscover.", "autoconfig.",
                    "cpcalendars.", "cpcontacts.", "whm.", "ftp.", "smtp.", "imap.", "pop.")


def db_connect():
    DB.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB, timeout=60)
    con.execute("PRAGMA journal_mode=WAL")  # база общая с tg_snowball.py и site_crawler.py
    con.execute("""
        CREATE TABLE IF NOT EXISTS domains(
            domain TEXT PRIMARY KEY,
            first_seen_post TEXT NOT NULL,
            count INTEGER NOT NULL DEFAULT 1,
            source TEXT NOT NULL DEFAULT 'telegram'
        )
    """)
    if "source" not in {r[1] for r in con.execute("PRAGMA table_info(domains)")}:
        con.execute("ALTER TABLE domains ADD COLUMN source TEXT NOT NULL DEFAULT 'telegram'")
    return con


def query(client, word):
    """Список записей crt.sh или None, если все попытки неудачны."""
    for attempt in range(1, RETRIES + 1):
        t0 = time.monotonic()
        try:
            r = client.get("https://crt.sh/", params={"q": f"%{word}%", "output": "json"})
            if r.status_code == 200:
                return r.json()
            err = f"HTTP {r.status_code}"
        except httpx.HTTPError as e:
            err = type(e).__name__
        except ValueError:
            err = "ответ не JSON"
        print(f"  {word}: попытка {attempt}/{RETRIES} не удалась ({err}, {time.monotonic() - t0:.0f}с)")
        if attempt < RETRIES:
            time.sleep(RETRY_PAUSE * attempt)
    return None


def normalize(name):
    name = name.strip().lower().removeprefix("*.")
    for prefix in SERVICE_PREFIXES:
        if name.startswith(prefix):
            name = name[len(prefix):]
            break
    return host_key(name)


def keep(domain):
    return not is_excluded(domain) and (domain.endswith(".uz") or any(w in domain for w in UZ_WORDS))


def cleanup(con):
    """Убрать из domains домены CT, которые не проходят текущий фильтр (сохранены старой версией)."""
    bad = [(d,) for (d,) in con.execute("SELECT domain FROM domains WHERE source = 'ct'") if not keep(d)]
    con.executemany("DELETE FROM domains WHERE domain = ?", bad)
    con.commit()
    return len(bad)


def candidates(rows):
    """{домен: id сертификата} — только .uz или с узбекскими словами, без исключённых."""
    out = {}
    for row in rows:
        names = f"{row.get('common_name') or ''}\n{row.get('name_value') or ''}".split()
        for name in names:
            d = normalize(name)
            if d and d not in out and keep(d):
                out[d] = row.get("id")
    return out


def run_once(con, client):
    total_new = 0
    for i, word in enumerate(WORDS):
        if i:
            time.sleep(QUERY_PAUSE)
        rows = query(client, word)
        if rows is None:
            print(f"{word}: crt.sh не ответил, пропускаю")
            continue
        found = candidates(rows)
        new = 0
        for d, cert_id in found.items():
            cur = con.execute("INSERT OR IGNORE INTO domains(domain, first_seen_post, count, source) VALUES(?,?,1,'ct')",
                              (d, f"crt.sh/?id={cert_id}"))
            new += cur.rowcount
        con.commit()
        uz = sum(d.endswith(".uz") for d in found)
        print(f"{word}: сертификатов {len(rows)}, доменов {len(found)} (.uz: {uz}), новых {new}")
        total_new += new
    return total_new


def print_stats(con):
    ct = con.execute("SELECT COUNT(*), SUM(domain LIKE '%.uz') FROM domains WHERE source = 'ct'").fetchone()
    print(f"=== доменов из CT: {ct[0]} (.uz: {ct[1] or 0}) | всего доменов: "
          f"{con.execute('SELECT COUNT(*) FROM domains').fetchone()[0]}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--loop", action="store_true", help="повторять раз в час; выход по Ctrl+C")
    args = ap.parse_args()
    # Фоновый запуск из sh-скрипта наследует «игнорировать SIGINT»: возвращаем Ctrl+C / pkill -INT.
    signal.signal(signal.SIGINT, signal.default_int_handler)
    con = db_connect()
    removed = cleanup(con)
    if removed:
        print(f"из domains убрано доменов CT, не проходящих фильтр: {removed}")
    try:
        with httpx.Client(timeout=TIMEOUT, headers={"User-Agent": USER_AGENT}) as client:
            while True:
                new = run_once(con, client)
                print(f"новых доменов за проход: {new}")
                print_stats(con)
                if not args.loop:
                    break
                print(f"сплю {LOOP_EVERY // 60} мин")
                time.sleep(LOOP_EVERY)
    except KeyboardInterrupt:
        con.rollback()
        print("\nостановлено по Ctrl+C")
        print_stats(con)
    finally:
        con.close()


if __name__ == "__main__":
    main()
