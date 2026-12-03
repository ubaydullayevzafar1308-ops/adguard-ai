import json, sys
from eval.score_text import system, naive, metrics
from eval.candidate_v2 import make
L = json.load(open('eval/data/labeled.json')); sp = sys.argv[1]; X = [i for i in L if i['split'] == sp]
F = dict(brands=False, promise=False, news_guard=False, betname=False, obf_guard=False)
steps = [('0 простой поиск слов', naive), ('1 текущая система', system)]; on = dict(F)
for k, name in [('brands', '2 + бренды букмекеров'), ('betname', '3 + незнакомые букмекеры + призыв'), ('promise', '4 + раздачи и «похудение»'), ('news_guard', '5 + новости не реклама'), ('obf_guard', '6 + обфускация только с другими рисками')]:
    on[k] = True; steps.append((name, make(**on)))
print(f"{'вариант':42} | в очередь (красн.+жёлт.): точн. полн. ложных | только красные: точн. полн.")
for n, f in steps:
    q = metrics(X, f, ('red', 'yellow')); r = metrics(X, f)
    print(f"{n:42} | {q['precision']:.2f}  {q['recall']:.2f}  {q['fp']:3d}/{q['fp']+q['tn']:<3d}         | {r['precision']:.2f}  {r['recall']:.2f}")
