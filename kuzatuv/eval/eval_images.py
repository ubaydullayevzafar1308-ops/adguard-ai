"""Поиск похожих креативов на реальных картинках: оригинал против искажённой копии и против чужих картинок.
Пары «та же картинка» строятся искажениями (обрезка, водяной знак, пережатие, уменьшение, плашка) — ответ известен точно."""
import glob, io, json, random, sys
from PIL import Image, ImageDraw, ImageFont, ImageEnhance
from kuzatuv.inference import service as inf
from kuzatuv.inference.similarity import cosine, hamming, image_similarity
random.seed(11)
fs = sorted(glob.glob('eval/data/img/*')); random.shuffle(fs)
fs = fs[:int(sys.argv[1]) if len(sys.argv) > 1 else 120]
def jpg(im, q=90): b = io.BytesIO(); im.convert('RGB').save(b, 'JPEG', quality=q); return b.getvalue()
try: F = ImageFont.truetype('/System/Library/Fonts/Supplemental/Arial.ttf', 36)
except Exception: F = ImageFont.load_default()
def crop(im, p): w, h = im.size; return im.crop((int(w*p), int(h*p), int(w*(1-p)), int(h*(1-p))))
def wm(im): im = im.copy(); ImageDraw.Draw(im).text((im.width*0.05, im.height*0.85), '@reklama_kanal', fill=(255,255,255), font=F); return im
def plate(im): im = im.copy(); d = ImageDraw.Draw(im); d.rectangle([0, 0, im.width, im.height*0.15], fill=(20,20,20)); d.text((10, 8), 'AKSIYA BONUS 100%', fill=(255,220,0), font=F); return im
T = {'обрезка 5%': lambda im: jpg(crop(im, .05)), 'обрезка 12%': lambda im: jpg(crop(im, .12)), 'водяной знак': lambda im: jpg(wm(im)),
     'пережатие q25': lambda im: jpg(im, 25), 'уменьшение x2': lambda im: jpg(im.resize((max(64, im.width//2), max(64, im.height//2)))),
     'плашка сверху': lambda im: jpg(plate(im)), 'ярче +25%': lambda im: jpg(ImageEnhance.Brightness(im).enhance(1.25))}
base = []
for f in fs:
    im = Image.open(f).convert('RGB'); im.thumbnail((1280, 1280)); raw = jpg(im, 92); base.append((f, im, raw))
embB = inf.clip_batch([b[2] for b in base]); E = [e.vector if hasattr(e, 'vector') else list(e) for e in embB]
P = [inf.pdq(b[2]) for b in base]; V = [inf.pdq_variants(b[2]) for b in base]
def feats(raw): return inf.pdq(raw), inf.pdq_variants(raw)
rows = []
for k, (f, im, raw) in enumerate(base):
    for name, fn in T.items():
        t = fn(im); p, v = feats(t); e = inf.clip(t); ev = e.vector if hasattr(e, 'vector') else list(e)
        rows.append(dict(y=1, kind=name, i=k, pdq=1 - hamming(P[k], p)/256, pdqv=1 - hamming(V[k], v)/256, clip=cosine(E[k], ev), sim=image_similarity(V[k], v, E[k], ev)))
for _ in range(len(base) * len(T)):
    a, b = random.sample(range(len(base)), 2)
    rows.append(dict(y=0, kind='чужая', i=a, j=b, pdq=1 - hamming(P[a], P[b])/256, pdqv=1 - hamming(V[a], V[b])/256, clip=cosine(E[a], E[b]), sim=image_similarity(V[a], V[b], E[a], E[b])))
json.dump(rows, open('eval/data/img_pairs.json', 'w'))
print(len(base), 'картинок', len(rows), 'пар')
