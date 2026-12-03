"""Проверка рабочей реализации (не обёртки): словари из сидов + scoring.py текущего дерева."""
import sys, json, re, collections
root = sys.argv[1]; sys.path.insert(0, root)
import kuzatuv, pathlib
assert pathlib.Path(kuzatuv.__file__).resolve().is_relative_to(pathlib.Path(root).resolve()), kuzatuv.__file__
from kuzatuv.classificator.scoring import CompiledRuleSet, ScoringInput, score_post
from kuzatuv.knowledge.seed import dictionary_terms
RS = json.load(open('eval/data/ruleset_v1.json'))
for it in json.load(open(f'{root}/data/seeds/knowledge/dictionaries.json'))['dictionaries']:
    RS['dictionaries'][it['code']]['terms'] = [dict(term=t.term, lang=t.lang, fuzzy=t.fuzzy) for t in dictionary_terms(it)]
C = CompiledRuleSet.from_any(RS)
def st(i): 
    r = score_post(ScoringInput(text=i['text'], links=i['links'], username=i['channel'], has_reklama_mark=i['has_mark']), C); return r.status, r.score, r.features
def met(X):
    tp = fp = fn = tn = 0
    for i in X:
        if i['label'] == 'borderline': continue
        h = st(i)[0] != 'green'; y = i['label'] == 'violation'; tp += h and y; fp += h and not y; fn += (not h) and y; tn += (not h) and not y
    return f"найдено {tp}/{tp+fn} ложных {fp}/{fp+tn}"
A = [i for i in json.load(open('eval/data/holdout_labeled.json')) if i['set'] == 'holdout']; B = json.load(open('eval/data/holdout2_labeled.json'))
print('незнакомые 1:', met(A), '| 2:', met(B), '| вместе:', met(A + B))
real = json.load(open('eval/data/real_posts.json')); hit = []; cnt = collections.Counter()
for r in real:
    s, sc, f = st(r); cnt[s] += 1
    if any(x['code'] == 'forbidden_topic' for x in f): hit.append((r, s, sc, [x for x in f if x['code'] == 'forbidden_topic'][0]['fragment']))
print('реальные посты', len(real), dict(cnt), '| forbidden_topic:', len(hit))
if len(sys.argv) > 2:
    for r, s, sc, fr in hit: print(' ', r['post_id'], r['channel'], s, sc, repr(fr), '|', re.sub(r'\s+', ' ', r['text'])[:95])
