"""Скорость OCR на реальных картинках внутри образа пайплайна. Аргументы: имя_детектора имя_распознавателя N"""
import sys, time, json, glob, statistics as st, os
os.environ.setdefault('PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK','True')
import numpy as np
from PIL import Image
from paddleocr import PaddleOCR
det, rec, n = sys.argv[1], sys.argv[2], int(sys.argv[3])
kw = dict(use_doc_orientation_classify=False, use_doc_unwarping=False, use_textline_orientation=False, device='cpu', cpu_threads=8)
kw.update(lang='ru') if det == 'current' else kw.update(text_detection_model_name=det, text_recognition_model_name=rec)
e = PaddleOCR(**kw)
fs = sorted(glob.glob('/eval/img/*'))[:n]
e.predict(np.array(Image.open(fs[0]).convert('RGB')))
ts, out = [], {}
for f in fs:
    a = np.array(Image.open(f).convert('RGB'))[:, :, ::-1]
    t = time.time(); r = e.predict(a); ts.append(time.time() - t)
    d = r[0].json['res']; out[os.path.basename(f)] = [[x, float(s)] for x, s in zip(d['rec_texts'], d['rec_scores'])]
print('RESULT', json.dumps(dict(det=det, n=len(ts), median=round(st.median(ts), 2), mean=round(st.mean(ts), 2), p95=round(sorted(ts)[int(.95 * len(ts)) - 1], 2))))
json.dump(out, open(f'/eval/ocr_{det}.json', 'w'), ensure_ascii=False)
