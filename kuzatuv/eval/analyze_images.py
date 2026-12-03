"""Сводка по похожим картинкам. Порог 88 и формула — как на стенде; базовый вариант — обычный PDQ с порогом 31 бит из 256."""
import json, collections
from sklearn.metrics import roc_auc_score
R = json.load(open('eval/data/img_pairs.json')); y = [r['y'] for r in R]
P = [r for r in R if r['y']]; N = [r for r in R if not r['y']]
M = {'PDQ, один хеш (базовый)': ('pdq', 1 - 31/256), 'PDQ + варианты обрезки': ('pdqv', 1 - 31/256), 'CLIP отдельно': ('clip', .88), 'PDQ + CLIP, порог 88 (стенд)': ('sim', 88.0), 'PDQ + CLIP, порог 72 (вероятно)': ('sim', 72.0)}
print('пар «та же картинка»', len(P), '· «разные»', len(N)); out = {}
for n, (k, t) in M.items():
    tp = sum(r[k] >= t for r in P); fp = sum(r[k] >= t for r in N)
    out[n] = dict(recall=round(tp/len(P), 3), false=fp, neg=len(N), precision=round(tp/max(1, tp+fp), 3), auc=round(roc_auc_score(y, [r[k] for r in R]), 4))
    print(f"{n:34} найдено {tp/len(P):.1%}  ложных {fp}/{len(N)}  AUC {out[n]['auc']}")
kinds = collections.defaultdict(list)
for r in P: kinds[r['kind']].append(r)
print('\nнайдено по видам искажений: PDQ один хеш → стенд (порог 88)')
for k, v in kinds.items():
    a = sum(r['pdq'] >= 1-31/256 for r in v)/len(v); b = sum(r['sim'] >= 88 for r in v)/len(v); out.setdefault('по видам', {})[k] = [round(a, 3), round(b, 3)]; print(f"{k:16} {a:5.0%} → {b:5.0%}")
top = sorted(N, key=lambda r: -r['sim'])[:5]; print('самые похожие «разные»:', [(round(r['sim'], 1)) for r in top])
json.dump(out, open('eval/data/img_result.json', 'w'), ensure_ascii=False, indent=1)
