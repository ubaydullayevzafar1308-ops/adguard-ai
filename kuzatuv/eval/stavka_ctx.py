import json, re, sys
sys.path.insert(0, sys.argv[1])
from kuzatuv.classificator.scoring import BET_CTA_RE
W = re.compile(r"(?<!\w)(stavka|stavkalar|ставк)\w*", re.I)
A = [i for i in json.load(open('eval/data/holdout_labeled.json')) if i['set'] == 'holdout']
print('— нарушения (набор 1, уже открытый)')
for i in A:
    if i['label'] == 'violation' and W.search(i['text']): print(' ', BET_CTA_RE.findall(i['text'])[:4], '|', re.sub(r'\s+', ' ', i['text'])[:150])
print('— обычные реальные посты')
for r in json.load(open('eval/data/real_posts.json')):
    m = re.search(r"(?<!\w)(stavka|stavkalar|ставка|ставкалар|ставки)(?!\w)", r['text'], re.I)
    if m: s = max(0, m.start() - 45); print(' ', r['post_id'], r['channel'], BET_CTA_RE.findall(r['text'])[:4], '|', re.sub(r'\s+', ' ', r['text'][s:m.end() + 45]))
