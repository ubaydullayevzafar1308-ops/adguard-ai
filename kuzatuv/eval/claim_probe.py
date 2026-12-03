"""Обещание результата в цифрах или с гарантией: «1 oyda -12 kg», «гарантия 100%», «natija kafolatlanadi»."""
import json, re
W = r"(?:oyda|kunda|hafta\w*|oy\b|кунда|ойда|ҳафта\w*|недел\w*|месяц\w*|дн(?:ей|я)|курс\w*)"
LOSS = re.compile(r"(?:[-–−]\s*\d{1,2}(?:\s*[-–]\s*\d{1,2})?\s*(?:kg|кг)|\d{1,2}(?:\s*[-–]\s*\d{1,2})?\s*(?:kg|кг)\s*(?:gacha|гача|ga\b|га\b|ozi|ози|yo['ʻ’]?qot|йўқот|похуд|сброс|минус))", re.I)
GUAR = re.compile(r"(?:100\s*%|гаранти\w*|kafolat\w*|кафолат\w*)[^.!\n]{0,25}(?:natija\w*|натижа\w*|результат\w*|effekt\w*|эффект\w*|ozi\w*|ози\w*|похуд\w*)|(?:natija\w*|натижа\w*|результат\w*|effekt\w*|эффект\w*|ozi\w*|ози\w*)[^.!\n]{0,25}(?:100\s*%|гаранти\w*|kafolat\w*|кафолат\w*)", re.I)
def hit(t): return [m.group(0) for r in (LOSS, GUAR) for m in r.finditer(t)][:2]
P = json.load(open('eval/data/olx_probe.json')); H = [x for x in P if x['q'] in ('ozdiruvchi', 'капсулы для похудения', 'жиросжигатель', 'чай для похудения')]
h = [(x, hit(x['text'])) for x in H]; print('OLX, похудение:', len(H), 'с обещанием результата', sum(bool(b) for _, b in h))
for x, b in [z for z in h if z[1]][:24]: print('  ', b, '|', re.sub(r'\s+', ' ', x['text'])[:80])
ok = [i for i in json.load(open('eval/data/holdout_labeled.json')) + json.load(open('eval/data/holdout2_labeled.json')) if i['label'] == 'ok']
bad = [(i['channel'], hit(i['text'])) for i in ok if hit(i['text'])]; print('обычные посты Telegram', len(ok), 'ложных', len(bad), bad[:8])
real = [(r['post_id'], r['channel'], hit(r['text'])) for r in json.load(open('eval/data/real_posts.json')) if hit(r['text'])]; print('реальные новости/магазины 2592, совпадений', len(real), real[:8])
