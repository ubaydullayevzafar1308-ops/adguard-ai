"""Публичная история каналов t.me/s для замера качества. В основную БД не пишет. ~20 запросов в минуту."""
import json, sys, time, random, pathlib, httpx
sys.path.insert(0, '.')
from kuzatuv.collector.parser import parse_channel_page
OUT = pathlib.Path('eval/data/holdout2_posts.jsonl')
DEEP = {}
PROBE = """futbol stadionuz_official apk_lar uzbbet vikingpay evstan grambet pishiriqlar_tortlar_oshxona stavkatv telefon_admi limonbet yagonabet maslaxatlar foydali_maslahat buyurtma_5656 mikroqarz_admin buyurtma_mayka tugilgan_kun_admin astrojet_uz applecity_uz_admin tugulgan_kun_tabriklar operatorchi cityholder xojaka990 dreamland_development1 rating dorixona_com inlineuz olimpbet_uzbekistan zafaron_uz major inmv1 sitoraa_mee umidjon4578 burgutuzb fm90minutuz ozdiruvchi_maykalar_ozdiradigann futboltv_sporttv_uzsport_tv6 pmmarketinguz soglomhayot promokod_uz promokodlar bonus_uz aviator_signal mines_uz apk_uz stavka_uzb totalizator_uz keshbek_uz forex_signal crypto_uzb bitcoin_uz airdrop_uz uyda_ish onlayn_biznes vitaminlar tibbiyot_uz doktor_uz parhez fitnes_uz ozish_markazi tabiiy_kosmetika kosmetika_uz tibbiy_maslahat mebel_uz gullar arzon_uz chegirma_uz chegirmalar bozor_uz nasiya_savdo avto_kredit marketing_uz smm_uz dasturlash uy_bozor samarqand toshkent_ish buxoro andijon_uz fargona_uz namangan_uz""".split()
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
