"""Каналы с уже размеченными нарушениями: когда последний пост и сколько постов последней страницы ловят текущие правила."""
import json, time, random, collections, re
import httpx
from datetime import datetime, UTC, timedelta
from kuzatuv.collector.parser import parse_channel_page
from kuzatuv.knowledge.seed import dictionary_terms
from kuzatuv.classificator.scoring import CompiledRuleSet, ScoringInput, score_post
RS = json.load(open('eval/data/ruleset_v1.json'))
for it in json.load(open('data/seeds/knowledge/dictionaries.json'))['dictionaries']:
    RS['dictionaries'][it['code']]['terms'] = [dict(term=t.term, lang=t.lang, fuzzy=t.fuzzy) for t in dictionary_terms(it)]
C = CompiledRuleSet.from_any(RS)
bad = collections.Counter()
for f in ('labeled', 'holdout_labeled', 'holdout2_labeled'):
    for i in json.load(open(f'eval/data/{f}.json')):
        if i['label'] == 'violation': bad[i['channel']] += 1
have = {'sportuz', 'kun_uz'}; now = datetime.now(UTC); cl = httpx.Client(timeout=20, headers={'User-Agent': 'Mozilla/5.0 (compatible; KuzatuvMVP/0.1; public t.me/s preview reader)'})
print('каналов', len([c for c in bad if c not in have])); tot = collections.Counter()
for ch in [c for c, _ in bad.most_common() if c not in have]:
    time.sleep(2.6 + random.random()); r = cl.get(f'https://t.me/s/{ch}')
    if r.status_code != 200: print(ch, r.status_code); continue
    pg = parse_channel_page(r.text); ps = [p for p in pg.posts if p.published_at]
    if not ps: print(f'{ch:20} постов нет'); continue
    last = max(p.published_at for p in ps); st = collections.Counter(); fresh = collections.Counter()
    for p in ps:
        s = score_post(ScoringInput(text=p.text_raw, links=p.links, username=ch, has_reklama_mark=p.has_reklama_mark), C).status; st[s] += 1
        if now - p.published_at < timedelta(days=90): fresh[s] += 1
    tot['red'] += st['red']; tot['yellow'] += st['yellow']; tot['fresh_red'] += fresh['red']; tot['fresh_yellow'] += fresh['yellow']; tot['fresh_ch'] += bool(fresh)
    print(f"{ch:20} последний пост {last:%Y-%m-%d} подписчиков {pg.subscribers or '?':>7} | на странице красных {st['red']:2} жёлтых {st['yellow']:2} | за 90 дней красных {fresh['red']:2} жёлтых {fresh['yellow']:2}", flush=True)
print(dict(tot))
