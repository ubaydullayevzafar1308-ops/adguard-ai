"""Публичная история каналов t.me/s для замера качества. В основную БД не пишет. ~20 запросов в минуту."""
import json, sys, time, random, pathlib, httpx
sys.path.insert(0, '.')
from kuzatuv.collector.parser import parse_channel_page
OUT = pathlib.Path('eval/data/holdout_posts.jsonl')
DEEP = {}
PROBE = """linebet_uz linebetuz betwinner_uz betwinneruz megapari_uz 888starz_uz fonbet_uz parimatch_uz olimpbet_uz stavkauz stavka_tv prognozlar prognoz_futbol futbol_stavka futbol_prognozlar sport_stavka tikish_uz garov_uz jackpot_uz slot_uz poker_uz ruletka_uz luckyjet_uz crash_uz
ozdiruvchi ozdirish ozish ozish_sirlari tabiiy_davo tabiat_shifo dorivor dorivorlar shifobaxsh sogliq_uz sogliqni_tikla immunitet_uz kapsula_uz dieta_uz
konkurs_uz sovga_uz sovgalar aksiya_uz aksiyalar_uz yutuq_uz yutuqli tekin_uz bepul_uz investitsiya_uz invest_uz kriptovalyuta trading_uz treyding_uz binary_uz pul_uz pullar biznes_uz passiv_daromad
kinolar_uz kino_uz musiqa_uz retseptlar oshxona_uz kitob_uz kitoblar ingliz_tili texnika_uz telefon_bozor uy_joy kiyimlar moda_uz sayohat_uz ob_havo yangilik_uz""".split()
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
