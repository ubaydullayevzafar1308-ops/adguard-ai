import json,re
from eval.score_text import system, RS
L=[i for i in json.load(open('eval/data/labeled.json')) if i['split']=='dev']
for i in L:
    st,sc,fe=system(i)
    if (i['label']=='violation' and st!='red') or (i['label']=='ok' and st!='green'):
        print(f"{i['label'][:4]} {i['category'][:14]:14} {i['id']:18} {sc:3} {st:6} {fe} |",re.sub(r'\s+',' ',i['text'])[:130])
print('gambling terms:',[t['term'] for t in RS['dictionaries']['gambling']['terms']])
