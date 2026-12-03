"""Все варианты на двух наборах незнакомых каналов одним и тем же кодом скоринга: before = до исправления «mahsulotlar», after = после."""
import sys, json, importlib.util
which = sys.argv[1]
spec = importlib.util.spec_from_file_location('kuzatuv.classificator.scoring', f'eval/frozen/scoring_{which}.py')
import kuzatuv.classificator; m = importlib.util.module_from_spec(spec); sys.modules['kuzatuv.classificator.scoring'] = m; spec.loader.exec_module(m)
from eval.score_text import system, naive, metrics
from eval.candidate_v2 import make
from eval import candidate_v3 as v3
A = [i for i in json.load(open('eval/data/holdout_labeled.json')) if i['set'] == 'holdout']; B = json.load(open('eval/data/holdout2_labeled.json')); out = {}
for nm, X in (('набор 1', A), ('набор 2', B), ('вместе', A + B)):
    for n, f in (('простой поиск слов', naive), ('система', system), ('правила v2', make()), ('правила v3', v3.fn)):
        q = metrics(X, f, ('red', 'yellow')); out[f'{nm}|{n}'] = q
        print(f"{nm:8} {n:20} найдено {q['tp']:2}/{q['tp']+q['fn']} ложных {q['fp']:2}/{q['fp']+q['tn']} точность {q['precision']:.0%}")
json.dump(out, open(f'eval/data/pooled_{which}.json', 'w'), ensure_ascii=False, indent=1)
