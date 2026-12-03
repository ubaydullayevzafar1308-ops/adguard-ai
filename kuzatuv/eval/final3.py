import json, joblib, math
from eval.score_text import system, naive, metrics
from eval.train_clf import feat
from eval import candidate_v3 as v3
M=joblib.load('eval/data/clf.joblib'); K=json.load(open('eval/data/holdout2_labeled.json'))
P=dict(zip([i['id'] for i in K], M['model'].predict_proba([feat(i) for i in K])[:,1])); t=M['threshold']
clf=lambda i: 'yellow' if P[i['id']]>=t else 'green'
both=lambda i: v3.fn(i)[0] if v3.fn(i)[0]!='green' else clf(i)
def wil(k,n,z=1.96):
    p=k/n; d=1+z*z/n; c=p+z*z/(2*n); h=z*math.sqrt(p*(1-p)/n+z*z/(4*n*n)); return f"{(c-h)/d:.0%}–{(c+h)/d:.0%}"
R=json.load(open('eval/data/holdout2_result.json'))
for n,f in (('простой поиск слов',naive),('стенд',system),('правила v3',v3.fn),('обученная модель',clf),('ИТОГ: правила + модель',both)):
    q=metrics(K,f,('red','yellow')); R[n]=dict(queue=q)
    print(f"{n:24} найдено {q['tp']:2}/{q['tp']+q['fn']} ({q['recall']:.0%}, ДИ {wil(q['tp'],q['tp']+q['fn'])}) точность {q['precision']:.0%} ложных {q['fp']}/{q['fp']+q['tn']}")
json.dump(R,open('eval/data/holdout2_result.json','w'),ensure_ascii=False,indent=1)
