import sys, json, importlib.util
spec = importlib.util.spec_from_file_location('kuzatuv.classificator.scoring', 'eval/frozen/scoring_after.py')
import kuzatuv.classificator; m = importlib.util.module_from_spec(spec); sys.modules['kuzatuv.classificator.scoring'] = m; spec.loader.exec_module(m)
from eval.score_text import metrics
from eval.candidate_v2 import make
A = [i for i in json.load(open('eval/data/holdout_labeled.json')) if i['set'] == 'holdout']; B = json.load(open('eval/data/holdout2_labeled.json'))
for n, kw in (('v2 как измеряли', {}), ('без ослабления обфускации (по ТЗ)', dict(obf_guard=False)), ('без правила о новостях', dict(news_guard=False)), ('без незнакомых букмекеров', dict(betname=False))):
    q = metrics(A + B, make(**kw), ('red', 'yellow')); print(f"{n:36} найдено {q['tp']}/{q['tp']+q['fn']} ложных {q['fp']}/{q['fp']+q['tn']} точность {q['precision']:.0%}")
