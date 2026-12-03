"""Кандидат v3 = v2 + исправление нечёткого поиска + партнёрские ссылки букмекеров + термины из разобранных ошибок."""
import re
from rapidfuzz import fuzz
from eval import candidate_v2 as v2
from kuzatuv.classificator.scoring import CompiledRuleSet, ScoringInput, score_post, status_for
from kuzatuv.core.text import normalize
import copy
EXTRA_G = ['luckyjet', 'lucky jet', 'лига ставок', 'лиги ставок', 'лигу ставок', 'vikingpay']
EXTRA_P = ['reduksin', 'redukin', 'редуксин', "ozdiruvchi mayka", 'ozishkan', 'ozganla']
# партнёрская ссылка букмекерской сети: refpa12345.com или …/L?tag=s_123m_45c_
AFFIL = re.compile(r"refpa\w*\.|/L\?tag=[a-z]_\d+m_\d+c", re.I)
GENERIC = {'тикиш'}  # в v2 добавлен по ошибке: «тикиш» — ещё и «шитьё»
def _rs():
    rs = copy.deepcopy(v2.RS)
    g = [t for t in v2.BRANDS if t not in GENERIC] + EXTRA_G
    rs['dictionaries']['gambling']['terms'] += [{'term': t, 'fuzzy': False, 'lang': ''} for t in g]
    rs['dictionaries']['promises']['terms'] += [{'term': t, 'fuzzy': False, 'lang': ''} for t in v2.PROMISE + EXTRA_P]
    return CompiledRuleSet.from_any(rs)
C = _rs()
def whole_word(m):
    """Нечёткое совпадение засчитывается, только если слово целиком похоже на термин («mahsulotlar» ≠ «слотлар»)."""
    if m.get('kind') != 'fuzzy': return True
    return fuzz.ratio(normalize(m.get('fragment') or '').clean, normalize(m.get('term') or '').clean) >= 85
def fn(i):
    t = i['text'] or ''
    r = score_post(ScoringInput(text=t, links=i['links'], username=i['channel'], has_reklama_mark=i['has_mark']), C)
    w = {x.feature: x.weight for x in C.rules}; pts = {}
    for f in r.features:
        if f['code'] in ('forbidden_topic', 'promise') and not any(whole_word(m) for m in f['matches']): continue
        pts[f['code']] = f['weight']
    if 'forbidden_topic' not in pts and v2.CTA.search(t) and v2.BETNAME.search(t): pts['forbidden_topic'] = w['forbidden_topic']
    if 'forbidden_topic' in pts and v2.NEWS.search(t) and not v2.CTA.search(t): del pts['forbidden_topic']
    if AFFIL.search(t + ' ' + ' '.join(i['links'])): pts['forbidden_topic'] = w['forbidden_topic']
    if 'obfuscation' in pts and not ({'forbidden_topic', 'promise', 'blocked_domain'} & set(pts)): del pts['obfuscation']
    s = min(100, sum(pts.values())); return status_for(s, C.yellow, C.red), s, list(pts)
