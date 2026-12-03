"""Кандидат v2: те же правила, расширенные словари и две контекстные поправки. Каждый шаг включается отдельно."""
import copy, re
from eval.score_text import RS
from kuzatuv.classificator.scoring import CompiledRuleSet, ScoringInput, score_post, status_for

# шаг 1: бренды и написания (общеизвестные букмекеры + английское casino)
BRANDS = ['casino', 'online casino', 'onlayn casino', 'kasino', '1win', '1xbet', '1 xbet', 'linebet', '888starz', 'winwin', 'betwinner', 'mostbet', 'melbet',
          'pin up', 'pinup', 'fonbet', 'parimatch', 'olimpbet', 'betandreas', 'megapari', 'bookmaker', 'bukmeker idora', 'тикиш', 'ставка қил', 'garov qiling', 'stavka qiling']
# шаг 2: мошеннические раздачи и «чудо-похудение»
PROMISE = ["odam qo'shib", "odam qo'shganga", "odam qo'shgan", "kontakt qo'shgan", "odam qoshgan", "одам қўшиб", 'приведи друзей и получи телефон',
           'ozdiruvchi', 'ozdiradi', 'ozish kapsula', 'оздирувчи', 'оздириш', 'poxudeniya', 'похудение', 'жиросжигатель', 'yog‘larni yuvadi', "yog'larni yuvadi"]
CTA = re.compile(r"promo\s*-?\s*kod|промо\s*-?\s*код|\bbonus|бонус|depozit|депозит|\bapk\b|yuklab\s*ol|скача[йт]|ro['ʻ’`]?y[xh]atdan\s*o|зарегистрир|pul\s+yut|ютинг|yutib\s*ol", re.I)
NEWS = re.compile(r"заблокир|блокиров|bloklan|блоклан|чеклан|cheklan|taqiqla|тақиқла|запрет|запрещ|ogohlantir|огоҳлантир|предупрежда|jarima|жарима|штраф|qonunchilik|суд\b", re.I)
# незнакомые букмекеры: слово вида «topbet», «fairpari» — но только рядом с призывом скачать/зарегистрироваться
BETNAME = re.compile(r"\b[a-z0-9]{2,12}(?:bet|pari|spinbet|starz)\b", re.I)

def ruleset(brands=True, promise=True):
    rs = copy.deepcopy(RS)
    if brands: rs['dictionaries']['gambling']['terms'] += [{'term': t, 'fuzzy': False, 'lang': ''} for t in BRANDS]
    if promise: rs['dictionaries']['promises']['terms'] += [{'term': t, 'fuzzy': False, 'lang': ''} for t in PROMISE]
    return CompiledRuleSet.from_any(rs)

def make(brands=True, promise=True, news_guard=True, betname=True, obf_guard=True):
    c = ruleset(brands, promise)
    w = {r.feature: r.weight for r in c.rules}
    def fn(i):
        t = i['text'] or ''
        r = score_post(ScoringInput(text=t, links=i['links'], username=i['channel'], has_reklama_mark=i['has_mark']), c)
        codes = [f['code'] for f in r.features]; pts = {f['code']: f['weight'] for f in r.features}
        if betname and 'forbidden_topic' not in pts and CTA.search(t) and BETNAME.search(t): pts['forbidden_topic'] = w['forbidden_topic']
        if news_guard and 'forbidden_topic' in pts and NEWS.search(t) and not CTA.search(t): del pts['forbidden_topic']
        if obf_guard and 'obfuscation' in pts and not ({'forbidden_topic', 'promise', 'blocked_domain'} & set(pts)): del pts['obfuscation']
        s = min(100, sum(pts.values())); return status_for(s, c.yellow, c.red), s, list(pts)
    return fn
