import json
from eval.score_text import system, naive, metrics
from eval.candidate_v2 import make
from eval import candidate_v3 as v3
L=json.load(open('eval/data/labeled.json')); H=[i for i in json.load(open('eval/data/holdout_labeled.json')) if i['set']=='holdout']
for nm,X in (('dev',[i for i in L if i['split']=='dev']),('test',[i for i in L if i['split']=='test']),('незнакомые №1',H)):
    print(nm)
    for n,f in (('простой поиск слов',naive),('стенд',system),('v2',make()),('v3',v3.fn)):
        q=metrics(X,f,('red','yellow')); print(f"   {n:20} найдено {q['tp']:2}/{q['tp']+q['fn']:<2} точность {q['precision']:.0%} ложных {q['fp']}/{q['fp']+q['tn']}")
