import json, collections, math, subprocess
from sklearn.metrics import cohen_kappa_score as ck
from eval.score_text import system, naive, metrics
from eval.candidate_v2 import make
from eval import candidate_v3 as v3
now=[l.split()[0][:16] for l in subprocess.run(['shasum','-a','256','eval/candidate_v3.py','eval/candidate_v2.py'],capture_output=True,text=True).stdout.splitlines()]
assert now==open('eval/data/v3_frozen.sha').read().split(), 'правила изменены после заморозки'
S = 'eval/data/'
C=json.load(open(S+'annC/labels.json')); D=json.load(open(S+'annD/labels.json')); K=json.load(open('eval/data/holdout2_key.json'))
for i in K: i['id']=i['key']; i['A'],i['B']=C[str(i['n'])],D[str(i['n'])]; i['label']=i['A'] if i['A']==i['B'] else 'borderline'
json.dump(K,open('eval/data/holdout2_labeled.json','w'),ensure_ascii=False,indent=1)
print('согласие',round(sum(i['A']==i['B'] for i in K)/len(K),3),'kappa',round(ck([i['A'] for i in K],[i['B'] for i in K]),3), dict(collections.Counter(i['label'] for i in K)),'каналов с нарушениями',len({i['channel'] for i in K if i['label']=='violation'}))
def wil(k,n,z=1.96):
    if not n: return '—'
    p=k/n; d=1+z*z/n; c=p+z*z/(2*n); h=z*math.sqrt(p*(1-p)/n+z*z/(4*n*n)); return f"{(c-h)/d:.0%}–{(c+h)/d:.0%}"
out={}
for n,f in (('простой поиск слов',naive),('стенд',system),('v2',make()),('v3',v3.fn)):
    q=metrics(K,f,('red','yellow')); r=metrics(K,f); out[n]=dict(queue=q,red=r)
    print(f"{n:20} найдено {q['tp']}/{q['tp']+q['fn']} ({q['recall']:.0%}, ДИ {wil(q['tp'],q['tp']+q['fn'])}) точность {q['precision']:.0%} (ДИ {wil(q['tp'],q['tp']+q['fp'])}) ложных {q['fp']}/{q['fp']+q['tn']} | красные: найдено {r['recall']:.0%} точность {r['precision']:.0%}")
json.dump(out,open('eval/data/holdout2_result.json','w'),ensure_ascii=False,indent=1)
