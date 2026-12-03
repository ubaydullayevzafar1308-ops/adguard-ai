import json, re, collections
from kuzatuv.knowledge.seed import dictionary_terms
from kuzatuv.classificator.scoring import CompiledRuleSet, ScoringInput, score_post
RS = json.load(open('eval/data/ruleset_v1.json'))
for it in json.load(open('data/seeds/knowledge/dictionaries.json'))['dictionaries']:
    RS['dictionaries'][it['code']]['terms'] = [dict(term=t.term, lang=t.lang, fuzzy=t.fuzzy) for t in dictionary_terms(it)]
C = CompiledRuleSet.from_any(RS); X = json.load(open('eval/data/olx_probe.json')); by = collections.Counter(); ex = {}
for x in X:
    r = score_post(ScoringInput(text=x['text'], links=x['links'], username=x['u'], has_reklama_mark=True), C)
    for f in r.features:
        m = f['matches'][0]; k = (f['code'], str(m.get('term') or m.get('kind')), f['fragment'].lower()[:30]); by[k] += 1; ex.setdefault(k, (x['q'], re.sub(r'\s+', ' ', x['text'])[:70]))
for k, n in by.most_common(45): print(n, k, ex[k])
