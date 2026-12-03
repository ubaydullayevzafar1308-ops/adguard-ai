"""Страница ручной проверки: 100 случайных реальных постов, без меток и баллов. Ответы — в localStorage страницы."""
import json, random, re, sys
items = [i for i in json.load(open(sys.argv[1])) if i.get('set', 'holdout') != 'mine_test']
random.seed(100); random.shuffle(items); items = items[:100]
mask = lambda t: re.sub(r'(\+?998[\s\-()]*\d{2})[\s\-()]*\d{3}[\s\-]*\d{2}[\s\-]*(\d{2})', r'\1 ***-**-\2', t)
data = [dict(k=i['key'], t=mask(i['text'])) for i in items]
open('eval/check/posts.js', 'w', encoding='utf-8').write('const POSTS=' + json.dumps(data, ensure_ascii=False).replace('</', '<\\/') + ';')
print(len(data), 'постов')
