import asyncio, json, re, collections, sys, logging
from kuzatuv.collector.olx import OlxClient, parse_offer, load_queries
from kuzatuv.knowledge.seed import dictionary_terms
from kuzatuv.classificator.scoring import CompiledRuleSet, ScoringInput, score_post
RS = json.load(open('eval/data/ruleset_v1.json'))
for it in json.load(open('data/seeds/knowledge/dictionaries.json'))['dictionaries']:
    RS['dictionaries'][it['code']]['terms'] = [dict(term=t.term, lang=t.lang, fuzzy=t.fuzzy) for t in dictionary_terms(it)]
C = CompiledRuleSet.from_any(RS)
async def main():
    out = {}
    async with OlxClient() as c:
        for q in load_queries():
            offers = await c.search(q); ps = [p for p in (parse_offer(o) for o in offers) if p]
            for p in ps: out.setdefault(p.message_id, dict(q=q, id=p.message_id, text=p.text_raw, links=p.links, u=p.username, img=len(p.image_urls)))
            print(f"{q:28} объявлений {len(ps)}", flush=True)
    json.dump(list(out.values()), open('eval/data/olx_probe.json', 'w'), ensure_ascii=False)
logging.disable(logging.INFO); asyncio.run(main())
X = json.load(open('eval/data/olx_probe.json')); print('всего уникальных', len(X))
for mark in (True, False):
    cnt = collections.Counter(); ex = collections.defaultdict(list)
    for x in X:
        r = score_post(ScoringInput(text=x['text'], links=x['links'], username=x['u'], has_reklama_mark=mark), C); cnt[r.status] += 1; ex[r.status].append((r.score, '+'.join(f['code'] for f in r.features), x['q'], re.sub(r'\s+', ' ', x['text'])[:90]))
    print('пометка есть' if mark else 'пометки нет', dict(cnt))
    for s in ('red', 'yellow'):
        for e in ex[s][:14]: print('  ', s, e)
