"""OCR: точность на баннерах с известным текстом (uz латиница/кириллица, ru) поверх реальных фото; скорость детекторов."""
import glob, io, json, random, sys, time, os, re
os.environ.setdefault('PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK', 'True')
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from paddleocr import PaddleOCR
from rapidfuzz.distance import Levenshtein
TXT = {'uz_lat': ["Onlayn kazino bonus 200%", "Birinchi depozitga sovg'a", "Kafolatlangan daromad oling", "Promokod LUCKY777 kiriting", "Ro'yxatdan o'ting va yuting", "Tabiiy dori bilan davolaydi", "Kredit 5 daqiqada beramiz", "Chegirma 50% faqat bugun"],
       'uz_cyr': ["Онлайн казино бонус 200%", "Биринчи депозитга совға", "Кафолатланган даромад олинг", "Промокод LUCKY777 киритинг", "Рўйхатдан ўтинг ва ютинг", "Табиий дори билан даволайди", "Қарз олиш жуда осон", "Чегирма фақат бугун"],
       'ru': ["Онлайн казино бонус 200%", "Гарантированный доход каждый месяц", "Введите промокод LUCKY777", "Зарегистрируйтесь и выигрывайте", "Кредит за 5 минут без справок", "Скидка 50% только сегодня", "Лечит диабет за неделю", "Ставки на спорт без риска"]}
random.seed(5); fs = sorted(glob.glob('eval/data/img/*')); F = '/System/Library/Fonts/Supplemental/Arial Unicode.ttf'
items = []
for lang, arr in TXT.items():
    for t in arr:
        im = Image.open(random.choice(fs)).convert('RGB').resize((900, 900)); d = ImageDraw.Draw(im); f = ImageFont.truetype(F, random.choice([40, 52, 64]))
        x, y = 40, random.randint(80, 760); w = d.textlength(t, font=f)
        if w > 820: f = ImageFont.truetype(F, int(f.size * 820 / w)); w = d.textlength(t, font=f)
        if random.random() < .6: d.rectangle([x-12, y-8, x+w+12, y+f.size+18], fill=random.choice([(20, 20, 60), (180, 20, 20), (250, 240, 60)])); col = (255, 255, 255) if im.getpixel((x-6, y)) != (250, 240, 60) else (0, 0, 0)
        else: col = (255, 255, 255)
        d.text((x, y), t, fill=col, font=f, stroke_width=0 if random.random() < .5 else 2, stroke_fill=(0, 0, 0)); items.append((lang, t, im))
norm = lambda s: re.sub(r"[^\w%]+", '', s.lower().replace('‘', "'").replace('ʻ', "'"))
MODELS = {'текущий (server det)': dict(lang='ru'), 'лёгкий (mobile det)': dict(text_detection_model_name='PP-OCRv5_mobile_det', text_recognition_model_name='eslav_PP-OCRv5_mobile_rec')}
out = {}
for name, kw in MODELS.items():
    e = PaddleOCR(use_doc_orientation_classify=False, use_doc_unwarping=False, use_textline_orientation=False, device='cpu', cpu_threads=4, **kw)
    e.predict(np.array(items[0][2])); res = {}; ts = []
    for lang, t, im in items:
        s = time.time(); d = e.predict(np.array(im)[:, :, ::-1])[0].json['res']; ts.append(time.time() - s)
        got = ' '.join(d['rec_texts']); cand = min((Levenshtein.normalized_distance(norm(t), norm(x)) for x in [got] + d['rec_texts']), default=1.0)
        kw_ = [w for w in re.findall(r'\w{5,}', t.lower()) if norm(w)]; hit = sum(norm(w) in norm(got) for w in kw_) / max(1, len(kw_))
        res.setdefault(lang, []).append((cand, hit))
    out[name] = {l: dict(n=len(v), CER=round(float(np.mean([a for a, _ in v])), 3), words=round(float(np.mean([b for _, b in v])), 3)) for l, v in res.items()} | {'sec_per_image': round(float(np.median(ts)), 2)}
    print(name, json.dumps(out[name], ensure_ascii=False), flush=True)
json.dump(out, open('eval/data/ocr_result.json', 'w'), ensure_ascii=False)
