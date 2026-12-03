"""Первая обученная модель проекта: TF-IDF по буквосочетаниям + логистическая регрессия. Финальный набор (holdout2) не используется.
Обучение: размеченные посты dev/test/holdout1 + случайные реальные посты как слабая «норма». Порог — по перекрёстной проверке с разбиением ПО КАНАЛАМ."""
import json, re, random, joblib, numpy as np
from urllib.parse import urlparse
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline, make_union
from sklearn.model_selection import StratifiedGroupKFold
from sklearn.metrics import average_precision_score
from kuzatuv.core.text import normalize
random.seed(3)
def feat(i):
    hosts = ' '.join('host_' + urlparse(l).netloc.replace('.', '_') for l in i['links'] if l.startswith('http') and 't.me' not in l)
    t = re.sub(r'https?://\S+|@\w+', ' ', i['text'] or ''); t = re.sub(r'\d+', '0', normalize(t).clean); return (t + ' ' + hosts)[:3000]
def data():
    L = json.load(open('eval/data/labeled.json')); H = [i for i in json.load(open('eval/data/holdout_labeled.json')) if i['set'] == 'holdout']
    X = [i for i in L + H if i['label'] != 'borderline']; used = {i['id'] for i in X}
    susp = re.compile(r'1\s*xbet|melbet|linebet|1win|mostbet|promokod|bonus003|HITMUZ', re.I)
    real = [dict(id=str(r['post_id']), channel=r['channel'], text=r['text'], links=r['links'], label='ok', weak=1) for r in json.load(open('eval/data/real_posts.json'))
            if str(r['post_id']) not in used and not susp.search(r['text'])]
    return X + random.sample(real, 1200)
def model(C=10): return make_pipeline(TfidfVectorizer(analyzer='char_wb', ngram_range=(2, 5), min_df=2, sublinear_tf=True, max_features=60000), LogisticRegression(C=C, class_weight='balanced', max_iter=2000))
if __name__ == '__main__':
    D = data(); X = [feat(i) for i in D]; y = np.array([i['label'] == 'violation' for i in D]).astype(int); g = np.array([i['channel'] for i in D]); strong = np.array([not i.get('weak') for i in D])
    print('обучение:', len(D), 'постов, нарушений', y.sum(), 'каналов', len(set(g)), 'из них с нарушениями', len(set(g[y == 1])))
    best = None
    for C in (1, 10, 100):
        p = np.zeros(len(D))
        for tr, te in StratifiedGroupKFold(5, shuffle=True, random_state=1).split(X, y, g):
            m = model(C).fit([X[k] for k in tr], y[tr]); p[te] = m.predict_proba([X[k] for k in te])[:, 1]
        ap = average_precision_score(y, p); print('C', C, 'AP по незнакомым каналам', round(ap, 3))
        if best is None or ap > best[0]: best = (ap, C, p)
    ap, C, p = best
    # порог: наибольшая полнота при точности не ниже 85% на незнакомых каналах
    th = max(((sum((p >= t) & (y == 1)), -t) for t in np.unique(np.round(p, 3)) if t > 0 and sum((p >= t) & (y == 1)) / max(1, sum(p >= t)) >= .85), default=(0, -.5)); t = -th[1]
    print('порог', round(t, 3), '| на незнакомых каналах: найдено', int(th[0]), 'из', y.sum(), '| ложных', int(sum((p >= t) & (y == 0))), 'из', int(sum(y == 0)))
    m = model(C).fit(X, y); joblib.dump(dict(model=m, threshold=float(t), C=C, n=len(D), pos=int(y.sum())), 'eval/data/clf.joblib'); np.save('eval/data/clf_cv.npy', p)
