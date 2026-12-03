"""Оценка скоринга по тексту (без OCR, графа и поиска похожих). Варианты: базовый и текущая система."""
import json, re, sys
from collections import Counter
from kuzatuv.classificator.scoring import CompiledRuleSet, ScoringInput, score_post
RS = json.load(open('eval/data/ruleset_v1.json')); C = CompiledRuleSet.from_any(RS)
def terms(code): return [t['term'].lower() for t in RS['dictionaries'][code]['terms']]
NAIVE = terms('gambling') + terms('promises')
def naive(i): t = (i['text'] or '').lower(); return 'red' if any(x in t for x in NAIVE) else 'green'
def system(i, c=C):
    r = score_post(ScoringInput(text=i['text'], links=i['links'], username=i['channel'], has_reklama_mark=i['has_mark']), c)
    return r.status, r.score, [f['code'] for f in r.features]
def metrics(items, fn, positive=('red',)):
    tp = fp = fn_ = tn = 0; yel = 0
    for i in items:
        if i['label'] == 'borderline': continue
        st = fn(i); st = st[0] if isinstance(st, tuple) else st
        hit = st in positive; y = i['label'] == 'violation'; yel += st == 'yellow'
        tp += hit and y; fp += hit and not y; fn_ += (not hit) and y; tn += (not hit) and not y
    P = tp / (tp + fp) if tp + fp else float('nan'); R = tp / (tp + fn_) if tp + fn_ else float('nan')
    return dict(n=tp+fp+fn_+tn, tp=tp, fp=fp, fn=fn_, tn=tn, precision=round(P, 3), recall=round(R, 3), yellow=yel)
if __name__ == '__main__':
    L = json.load(open('eval/data/labeled.json'))
    for sp in ('dev', 'test'):
        X = [i for i in L if i['split'] == sp]
        print(sp, 'naive   ', metrics(X, naive)); print(sp, 'system R ', metrics(X, system)); print(sp, 'system R+Y', metrics(X, system, ('red', 'yellow')))
