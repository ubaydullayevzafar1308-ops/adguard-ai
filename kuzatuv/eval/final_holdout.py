import json, collections, math, hashlib
from sklearn.metrics import cohen_kappa_score as ck
from eval.score_text import system, naive, metrics
from eval.candidate_v2 import make
S = 'eval/data/'
assert hashlib.sha256(open('eval/candidate_v2.py','rb').read()).hexdigest()[:16]==open('eval/data/v2_frozen.sha').read().strip(), 'правила изменены после заморозки'
def lab(d): x=json.load(open(S+d+'/labels.json')); x.update(json.load(open(S+d+'/labels_full.json'))); return x
A,B=lab('annA'),lab('annB'); K=json.load(open('eval/data/holdout_key.json'))
for i in K: a,b=A[str(i['n'])],B[str(i['n'])]; i['A'],i['B']=a,b; i['label']=a if a==b else 'borderline'; i['id']=i['key']
print('согласие',round(sum(i['A']==i['B'] for i in K)/len(K),3),'kappa',round(ck([i['A'] for i in K],[i['B'] for i in K]),3))
json.dump(K,open('eval/data/holdout_labeled.json','w'),ensure_ascii=False,indent=1)
def wil(k,n,z=1.96):
    if not n: return ''
    p=k/n; d=1+z*z/n; c=p+z*z/(2*n); h=z*math.sqrt(p*(1-p)/n+z*z/(4*n*n)); return f"{(c-h)/d:.0%}–{(c+h)/d:.0%}"
res={}
for name,X in (('НОВЫЕ каналы',[i for i in K if i['set']=='holdout']),('мои отложенные, метки независимые',[i for i in K if i['set']=='mine_test'])):
    c=collections.Counter(i['label'] for i in X); print('\n==',name,dict(c),'каналов',len({i['channel'] for i in X}),'каналов с нарушениями',len({i['channel'] for i in X if i['label']=='violation'}))
    for n,f in (('простой поиск слов',naive),('текущая система',system),('улучшенные правила',make())):
        q=metrics(X,f,('red','yellow')); r=metrics(X,f); res[name+'|'+n]=dict(queue=q,red=r)
        print(f"{n:20} в очередь: найдено {q['tp']}/{q['tp']+q['fn']} ({q['recall']:.0%}, ДИ {wil(q['tp'],q['tp']+q['fn'])}) точность {q['precision']:.0%} (ДИ {wil(q['tp'],q['tp']+q['fp'])}) ложных {q['fp']}/{q['fp']+q['tn']} | красные: найдено {r['recall']:.0%} точность {r['precision']:.0%}")
json.dump(res,open('eval/data/holdout_result.json','w'),ensure_ascii=False,indent=1)
