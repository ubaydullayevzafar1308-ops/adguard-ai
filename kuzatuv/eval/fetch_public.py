"""Публичная история каналов t.me/s для замера качества. В основную БД не пишет. ~20 запросов в минуту."""
import json, sys, time, random, pathlib, httpx
sys.path.insert(0, '.')
from kuzatuv.collector.parser import parse_channel_page
OUT = pathlib.Path('eval/data/extra_posts.jsonl')
DEEP = {'sportuz': 12, 'kun_uz': 12, 'stadionuz': 5, 'championatasia': 5}
PROBE = """mostbet_uz mostbetuz mostbet_uzb 1xbet_uz 1xbetuz 1xbet_uzb pinup_uz pinupuz melbet_uz melbetuz 1win_uz 1winuz
stavka_uz stavkalar_uz prognoz_uz prognozuz futbol_prognoz futbolprognoz sport_prognoz bukmeker_uz kazino_uz casino_uz aviator_uz aviatoruz
forex_uz forexuz kripto_uz kriptouz pul_ishlash pulishlash pul_topish onlayn_daromad online_daromad daromad_uz daromaduz internetda_pul
kredit_uz kredituz mikroqarz nasiya_uz tabiiy_dori bad_uz sogliqni_saqlash vitamin_uz ozish_uz ozishuz futboluz futbol_uz tezkor_futbol sport_uz""".split()
cl = httpx.Client(timeout=15, headers={'User-Agent': 'Mozilla/5.0'}, follow_redirects=False)
def page(u, before=None):
    for wait in (0, 60, 120):
        time.sleep(wait + 3 + random.random())
        r = cl.get(f'https://t.me/s/{u}', params={'before': before} if before else None)
        if r.status_code != 429: return r
    return r
seen = set(); stat = {}
with OUT.open('w', encoding='utf-8') as f:
    def save(u, posts):
        n = 0
        for p in posts:
            k = (u, p.message_id)
            if k in seen: continue
            seen.add(k); n += 1
            d = {'channel': u, 'message_id': p.message_id, 'text': getattr(p, 'text', None) or getattr(p, 'text_raw', None),
                 'links': list(getattr(p, 'links', []) or []), 'has_mark': bool(getattr(p, 'has_reklama_mark', False)),
                 'images': list(getattr(p, 'images', None) or getattr(p, 'image_urls', None) or getattr(p, 'media', None) or [])}
            f.write(json.dumps(d, ensure_ascii=False, default=str) + '\n')
        f.flush(); return n
    for u in list(DEEP) + [x for x in PROBE if x not in DEEP]:
        before = None; tot = 0
        for _ in range(DEEP.get(u, 2)):
            r = page(u, before)
            if r.status_code != 200: break
            pg = parse_channel_page(r.text)
            if not pg.posts: break
            tot += save(u, pg.posts); before = min(p.message_id for p in pg.posts)
            if before <= 1: break
        stat[u] = tot; print(u, tot, flush=True)
print(json.dumps({k: v for k, v in stat.items() if v}))
