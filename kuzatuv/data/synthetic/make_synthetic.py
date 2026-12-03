"""Генератор синтетических данных Kuzatuv (раздел 9 ТЗ).

Что создаётся (детерминированно, ``--seed``, по умолчанию 20261203):

* каналы ``@syn_…`` — 3 сети (у каждой свой ID Яндекс Метрики, промокод, бот, общий домен-лендинг,
  варианты креатива-картинки) и 10 шумовых каналов (новости + легальная реклама с пометкой ``#reklama``);
* для каждого канала — HTML-страница в разметке ``t.me/s/<username>`` (``out/pages/<username>.html``);
  картинки постов встроены в страницу как ``data:image/jpeg;base64,…`` в ``background-image:url(...)``,
  чтобы страница проходила через ``collector.service.ingest_page_html`` без сети;
* картинки креативов (Pillow): оригинал, обрезка, водяной знак, другой фон, пережатие (``out/images``);
* лендинги — статические HTML с кодами Метрики / GA / FB Pixel (``sandbox/landings/<домен>/…``),
  один лендинг с JS-редиректом, страницы посредника с meta refresh; 1 заблокированный домен и 1 его
  зеркало с тем же трекером;
* ``out/manifest.json`` — ожидаемые сети/кластеры/зеркало/сценарии 7.4 для интеграционных тестов;
* ``out/blocklist.csv``, ``out/channels.csv`` — файлы для импорта (graph / integrator).

Домены — только в зоне ``.example``, телефоны — только ``+998 90 000-00-xx`` (вымышленные).
Личных данных людей нет.

Запуск::

    .venv/bin/python data/synthetic/make_synthetic.py            # перегенерировать out/ и sandbox/landings/
    .venv/bin/python data/synthetic/make_synthetic.py --check    # сверить сохранённые файлы с генерацией

Загрузка в БД (``make demo`` → ``kuzatuv/demo.py``): ``async def load(session) -> dict``.
"""

from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import html
import io
import json
import random
import shutil
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

GENERATOR_VERSION = 2
DEFAULT_SEED = 20261203
BASE_TIME = datetime(2026, 12, 1, 6, 0, tzinfo=UTC)
IMAGE_SIZE = 512

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
DEFAULT_OUT = HERE / "out"
DEFAULT_LANDINGS = ROOT / "sandbox" / "landings"

# Имена каталогов, которые генератор имеет право очищать перед записью (защита от rmtree не того пути).
_SAFE_OUT_NAMES = {"out", "landings"}


# =============================================================================================== модель


@dataclass
class Network:
    code: str
    name: str
    theme: str
    role: str  # ожидаемая гипотеза graph: operator | intermediary
    metrika: str
    ga: str
    gtm: str
    fb_pixel: str
    promo: str
    bot: str
    phone: str
    landing_domain: str
    channels: list[str]
    brands: list[dict[str, str]] = field(default_factory=list)
    domains: list[str] = field(default_factory=list)


@dataclass
class Post:
    key: str
    username: str
    message_id: int
    published_at: datetime
    text: str  # «сырой» текст: \n — перенос строки
    kind: str  # network_ad | filler | noise_news | noise_legal_ad | scenario
    network: str | None = None
    wave: int | None = None
    image: str | None = None  # имя файла в out/images
    links: list[str] = field(default_factory=list)
    views: int = 0
    phones: list[str] = field(default_factory=list)
    has_reklama_mark: bool = False
    brand: str | None = None
    expected: dict[str, Any] = field(default_factory=dict)


@dataclass
class Channel:
    username: str
    title: str
    subscribers: int
    kind: str  # network | noise
    network: str | None = None
    description: str = ""


@dataclass
class Landing:
    url: str
    domain: str
    path: str  # путь внутри домена, оканчивается на / или .html
    html: str
    trackers: dict[str, list[str]]
    network: str | None = None
    js_redirect_to: str | None = None
    meta_refresh_to: str | None = None
    status: str = "active"  # active | blocked | mirror


@dataclass
class Dataset:
    seed: int
    channels: list[Channel]
    networks: list[Network]
    posts: list[Post]
    landings: list[Landing]
    images: dict[str, bytes]
    image_meta: dict[str, dict[str, Any]]
    blocked_domains: list[dict[str, str]]
    mirrors: list[dict[str, str]]
    discoverable_channels: list[str]
    scenarios: dict[str, dict[str, Any]]
    creative_pairs: dict[str, list[list[str]]]


# =========================================================================================== картинки


def _font(size: int):
    from PIL import ImageFont

    return ImageFont.load_default(size=size)


def _noise_layer(rng: random.Random, size: int, amplitude: int):
    """Детерминированный шум (Image.effect_noise не зависит от нашего seed)."""
    from PIL import Image

    small = size // 4
    data = bytes(128 + rng.randint(-amplitude, amplitude) for _ in range(small * small))
    return Image.frombytes("L", (small, small), data).resize((size, size), Image.Resampling.BILINEAR)


def _gradient(size: int, top: tuple[int, int, int], bottom: tuple[int, int, int]):
    from PIL import Image

    img = Image.new("RGB", (size, size))
    px = img.load()
    for y in range(size):
        t = y / (size - 1)
        color = tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3))
        for x in range(size):
            px[x, y] = color
    return img


def _texture(img, rng: random.Random, amplitude: int = 18):
    from PIL import ImageChops

    noise = _noise_layer(rng, img.size[0], amplitude).convert("RGB")
    # overlay-подобное смешивание: добавляем отклонение шума от серого
    return ImageChops.add(img, noise, scale=1.0, offset=-128)


def _center_text(draw, y: int, text: str, size: int, fill, width: int) -> None:
    font = _font(size)
    box = draw.textbbox((0, 0), text, font=font)
    draw.text(((width - (box[2] - box[0])) // 2, y), text, font=font, fill=fill)


def creative_a(bg: tuple[tuple[int, int, int], tuple[int, int, int]], seed: int):
    """Сеть A (азартные игры): рулетка, «SPIN & WIN», бонус."""
    from PIL import ImageDraw

    s = IMAGE_SIZE
    img = _texture(_gradient(s, *bg), random.Random(seed))
    d = ImageDraw.Draw(img)
    cx, cy, r = s // 2, int(s * 0.47), int(s * 0.3)
    for i in range(16):
        color = (200, 20, 30) if i % 2 == 0 else (20, 20, 20)
        if i == 0:
            color = (10, 140, 60)
        d.pieslice([cx - r, cy - r, cx + r, cy + r], i * 22.5, (i + 1) * 22.5, fill=color, outline=(230, 190, 60))
    d.ellipse([cx - r // 4, cy - r // 4, cx + r // 4, cy + r // 4], fill=(230, 190, 60))
    d.ellipse([cx - r - 8, cy - r - 8, cx + r + 8, cy + r + 8], outline=(230, 190, 60), width=6)
    _center_text(d, 18, "SPIN & WIN", 52, (255, 215, 80), s)
    _center_text(d, s - 92, "BONUS 200%", 56, (255, 255, 255), s)
    return img


def creative_b(bg: tuple[tuple[int, int, int], tuple[int, int, int]], seed: int):
    """Сеть B (инвестиции): растущие столбцы, стрелка, «+30% OYIGA»."""
    from PIL import ImageDraw

    s = IMAGE_SIZE
    img = _texture(_gradient(s, *bg), random.Random(seed))
    d = ImageDraw.Draw(img)
    base = int(s * 0.82)
    for i, h in enumerate([70, 110, 150, 210, 280]):
        x0 = 60 + i * 82
        d.rectangle([x0, base - h, x0 + 56, base], fill=(60, 220, 120), outline=(240, 255, 240), width=3)
    d.line([(50, base - 60), (170, base - 140), (270, base - 170), (420, base - 320)], fill=(255, 220, 0), width=12)
    d.polygon([(440, base - 345), (395, base - 330), (430, base - 295)], fill=(255, 220, 0))
    for i in range(4):
        d.ellipse([360 + i * 8, 380 - i * 22, 440 + i * 8, 410 - i * 22], fill=(240, 190, 40), outline=(150, 100, 0))
    _center_text(d, 14, "+30% OYIGA", 60, (255, 255, 255), s)
    return img


def creative_c(bg: tuple[tuple[int, int, int], tuple[int, int, int]], seed: int):
    """Сеть C (БАДы, посредник): баночки витаминов, листья, «NATURAL 100%»."""
    from PIL import ImageDraw

    s = IMAGE_SIZE
    img = _texture(_gradient(s, *bg), random.Random(seed), amplitude=12)
    d = ImageDraw.Draw(img)
    for i, (x, h) in enumerate([(70, 230), (200, 280), (330, 210)]):
        top = int(s * 0.86) - h
        d.rounded_rectangle(
            [x, top, x + 110, int(s * 0.86)], radius=22, fill=(250, 250, 245), outline=(40, 120, 60), width=5
        )
        d.rectangle([x + 15, top - 34, x + 95, top], fill=(40, 120, 60))
        d.rectangle([x + 10, top + 60, x + 100, top + 120], fill=(255, 150, 40) if i != 1 else (230, 60, 90))
    for i in range(6):
        cx, cy = 60 + i * 80, 120 + (i % 2) * 30
        d.ellipse([cx - 34, cy - 14, cx + 34, cy + 14], fill=(70, 170, 70))
        d.line([(cx - 30, cy), (cx + 30, cy)], fill=(30, 100, 30), width=3)
    _center_text(d, 16, "NATURAL 100%", 54, (20, 90, 40), s)
    return img


def banner_ocr(seed: int):
    """Баннер, текст которого виден только OCR (9-23): крупные буквы KAZINO + BONUS."""
    from PIL import ImageDraw

    s = IMAGE_SIZE
    img = _texture(_gradient(s, (15, 15, 40), (60, 10, 60)), random.Random(seed), amplitude=8)
    d = ImageDraw.Draw(img)
    d.rectangle([24, 150, s - 24, 330], fill=(250, 250, 250))
    _center_text(d, 170, "KAZINO", 120, (200, 0, 30), s)
    _center_text(d, 380, "BONUS 200%", 64, (255, 215, 80), s)
    for i in range(5):
        d.ellipse([40 + i * 95, 40, 100 + i * 95, 100], fill=(230, 190, 60), outline=(120, 80, 0), width=4)
    return img


def noise_image(kind: str, seed: int):
    """Обычные картинки шумовых каналов (погода, книги, авто, город) — не похожи на креативы сетей."""
    from PIL import ImageDraw

    s = IMAGE_SIZE
    rng = random.Random(seed)
    if kind == "weather":
        img = _gradient(s, (110, 170, 240), (200, 230, 255))
        d = ImageDraw.Draw(img)
        d.ellipse([300, 60, 440, 200], fill=(255, 210, 40))
        for cx, cy in [(150, 260), (230, 240), (310, 270)]:
            d.ellipse([cx - 90, cy - 50, cx + 90, cy + 50], fill=(250, 250, 250))
        d.rectangle([0, 420, s, s], fill=(90, 160, 80))
    elif kind == "books":
        img = _gradient(s, (240, 230, 210), (210, 190, 160))
        d = ImageDraw.Draw(img)
        x = 40
        while x < s - 50:
            w = rng.randint(30, 60)
            h = rng.randint(220, 360)
            col = (rng.randint(40, 200), rng.randint(40, 200), rng.randint(40, 200))
            d.rectangle([x, 460 - h, x + w, 460], fill=col, outline=(30, 30, 30), width=2)
            x += w + 6
        d.rectangle([20, 460, s - 20, 480], fill=(120, 80, 40))
    elif kind == "car":
        img = _gradient(s, (200, 200, 210), (120, 120, 130))
        d = ImageDraw.Draw(img)
        d.rounded_rectangle([60, 250, 450, 360], radius=30, fill=(30, 60, 160))
        d.polygon([(140, 250), (190, 180), (340, 180), (400, 250)], fill=(30, 60, 160))
        d.polygon([(160, 248), (200, 195), (330, 195), (375, 248)], fill=(180, 210, 240))
        for cx in (140, 370):
            d.ellipse([cx - 45, 320, cx + 45, 410], fill=(20, 20, 20))
            d.ellipse([cx - 18, 347, cx + 18, 383], fill=(160, 160, 160))
    else:  # city
        img = _gradient(s, (250, 160, 90), (90, 60, 140))
        d = ImageDraw.Draw(img)
        x = 0
        while x < s:
            w = rng.randint(40, 80)
            h = rng.randint(120, 330)
            d.rectangle([x, s - h, x + w, s], fill=(30, 30, 50))
            for wy in range(s - h + 15, s - 10, 28):
                for wx in range(x + 8, x + w - 10, 18):
                    if rng.random() < 0.5:
                        d.rectangle([wx, wy, wx + 8, wy + 12], fill=(250, 220, 120))
            x += w + 4
    return _texture(img, rng, amplitude=10)


def _jpeg(img, quality: int = 88) -> bytes:
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="JPEG", quality=quality, optimize=False, progressive=False, subsampling=2)
    return buf.getvalue()


def variant_crop(img):
    """Обрезка по 4% слева и справа (без возврата к исходному размеру, как при репосте с обрезкой).

    Подобрано так, чтобы пара «оригинал / обрезка» давала >= 88 по формуле 7.2 (PDQ + CLIP): более сильная
    обрезка ломает PDQ (хеш не устойчив к сдвигу), см. data/synthetic/README.md.
    """
    w, h = img.size
    m = int(w * 0.04)
    return img.crop((m, 0, w - m, h))


def variant_watermark(img, label: str):
    """Полупрозрачный водяной знак (имя канала) поверх креатива."""
    from PIL import Image, ImageDraw

    base = img.convert("RGBA")
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    font = _font(30)
    d.rectangle([0, base.size[1] - 46, base.size[0], base.size[1]], fill=(0, 0, 0, 90))
    d.text((14, base.size[1] - 42), label, font=font, fill=(255, 255, 255, 170))
    d.text((base.size[0] - 150, 70), "©", font=_font(48), fill=(255, 255, 255, 110))
    return Image.alpha_composite(base, layer).convert("RGB")


def variant_recompress(img) -> bytes:
    """Пережатие: уменьшение до 75% и JPEG q=35."""
    from PIL import Image

    s = img.size[0]
    small = img.resize((int(s * 0.75), int(s * 0.75)), Image.Resampling.LANCZOS)
    return _jpeg(small, quality=35)


CREATIVES = {
    "A": (creative_a, ((70, 10, 90), (20, 0, 40)), ((10, 40, 90), (0, 10, 40))),
    "B": (creative_b, ((5, 60, 40), (0, 25, 15)), ((40, 40, 45), (10, 10, 15))),
    "C": (creative_c, ((215, 240, 250), (250, 250, 235)), ((250, 225, 230), (250, 245, 235))),
}

VARIANT_KINDS = ["original", "crop", "watermark", "other_background", "recompress"]


def build_images(seed: int) -> tuple[dict[str, bytes], dict[str, dict[str, Any]]]:
    images: dict[str, bytes] = {}
    meta: dict[str, dict[str, Any]] = {}

    def add(name: str, data: bytes, **info: Any) -> None:
        images[name] = data
        meta[name] = {"sha256": hashlib.sha256(data).hexdigest(), "content_type": "image/jpeg", **info}

    for idx, (code, (fn, bg, alt_bg)) in enumerate(CREATIVES.items()):
        cseed = seed + 101 * (idx + 1)
        orig = fn(bg, cseed)
        low = code.lower()
        add(f"creative_{low}_original.jpg", _jpeg(orig), creative=code, variant="original")
        add(f"creative_{low}_crop.jpg", _jpeg(variant_crop(orig)), creative=code, variant="crop")
        add(
            f"creative_{low}_watermark.jpg",
            _jpeg(variant_watermark(orig, f"@syn_{low}_promo")),
            creative=code,
            variant="watermark",
        )
        add(f"creative_{low}_bg.jpg", _jpeg(fn(alt_bg, cseed)), creative=code, variant="other_background")
        add(f"creative_{low}_recompress.jpg", variant_recompress(orig), creative=code, variant="recompress")

    add(
        "banner_ocr_kazino.jpg",
        _jpeg(banner_ocr(seed + 7)),
        creative="OCR",
        variant="original",
        ocr_text="KAZINO BONUS 200%",
    )
    for i, kind in enumerate(["weather", "books", "car", "city"]):
        add(f"noise_{kind}.jpg", _jpeg(noise_image(kind, seed + 500 + i)), creative=f"noise_{kind}", variant="original")
    return images, meta


# ============================================================================================ лендинги


def _tracker_snippets(metrika: str | None, ga: str | None, gtm: str | None, fb: str | None) -> str:
    parts: list[str] = []
    if metrika:
        parts.append(
            "<!-- Yandex.Metrika counter -->\n"
            '<script type="text/javascript">\n'
            "   (function(m,e,t,r,i,k,a){m[i]=m[i]||function(){(m[i].a=m[i].a||[]).push(arguments)};\n"
            "   m[i].l=1*new Date();k=e.createElement(t),a=e.getElementsByTagName(t)[0],k.async=1,k.src=r,"
            "a.parentNode.insertBefore(k,a)})\n"
            '   (window, document, "script", "https://mc.yandex.ru/metrika/tag.js", "ym");\n'
            f'   ym({metrika}, "init", {{clickmap:true, trackLinks:true, accurateTrackBounce:true}});\n'
            "</script>\n"
            f'<noscript><div><img src="https://mc.yandex.ru/watch/{metrika}" style="position:absolute; left:-9999px;"'
            ' alt="" /></div></noscript>\n'
            "<!-- /Yandex.Metrika counter -->"
        )
    if ga:
        parts.append(
            f'<script async src="https://www.googletagmanager.com/gtag/js?id={ga}"></script>\n'
            "<script>window.dataLayer = window.dataLayer || [];function gtag(){dataLayer.push(arguments);}\n"
            f"gtag('js', new Date()); gtag('config', '{ga}');</script>"
        )
    if gtm:
        parts.append(
            "<script>(function(w,d,s,l,i){w[l]=w[l]||[];w[l].push({'gtm.start':new Date().getTime(),event:'gtm.js'});"
            "var f=d.getElementsByTagName(s)[0],j=d.createElement(s);j.async=true;"
            f"j.src='https://www.googletagmanager.com/gtm.js?id='+i;f.parentNode.insertBefore(j,f);}})"
            f"(window,document,'script','dataLayer','{gtm}');</script>"
        )
    if fb:
        parts.append(
            "<script>!function(f,b,e,v,n,t,s){if(f.fbq)return;n=f.fbq=function(){n.callMethod?"
            "n.callMethod.apply(n,arguments):n.queue.push(arguments)};if(!f._fbq)f._fbq=n;n.push=n;n.loaded=!0;"
            "n.version='2.0';n.queue=[];t=b.createElement(e);t.async=!0;t.src=v;s=b.getElementsByTagName(e)[0];"
            "s.parentNode.insertBefore(t,s)}(window, document,'script','https://connect.facebook.net/en_US/fbevents.js');\n"
            f"fbq('init', '{fb}');\nfbq('track', 'PageView');</script>"
        )
    return "\n".join(parts)


def _page(title: str, body: str, head_extra: str = "", lang: str = "uz") -> str:
    return (
        "<!DOCTYPE html>\n"
        f'<html lang="{lang}">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{html.escape(title)}</title>\n"
        "<style>body{font-family:Arial,sans-serif;margin:0;background:#f4f4f8;color:#222}"
        ".hero{padding:48px 24px;text-align:center}.btn{display:inline-block;padding:14px 28px;border-radius:8px;"
        "background:#e5304a;color:#fff;text-decoration:none;font-weight:bold}.note{font-size:12px;color:#777}"
        "form{margin:24px auto;max-width:320px}input{width:100%;padding:8px;margin:4px 0}</style>\n"
        f"{head_extra}\n</head>\n<body>\n{body}\n</body>\n</html>\n"
    )


def _landing(
    url: str,
    title: str,
    body: str,
    *,
    network: str | None = None,
    metrika: str | None = None,
    ga: str | None = None,
    gtm: str | None = None,
    fb: str | None = None,
    head_extra: str = "",
    js_redirect_to: str | None = None,
    meta_refresh_to: str | None = None,
    status: str = "active",
) -> Landing:
    domain, path = _split_url(url)
    trackers = {
        "metrika": [metrika] if metrika else [],
        "ga": [ga] if ga else [],
        "gtm": [gtm] if gtm else [],
        "fb_pixel": [fb] if fb else [],
    }
    snippets = _tracker_snippets(metrika, ga, gtm, fb)
    return Landing(
        url=url,
        domain=domain,
        path=path,
        html=_page(title, body, head_extra=f"{head_extra}\n{snippets}".strip()),
        trackers=trackers,
        network=network,
        js_redirect_to=js_redirect_to,
        meta_refresh_to=meta_refresh_to,
        status=status,
    )


def _split_url(url: str) -> tuple[str, str]:
    rest = url.split("://", 1)[1]
    domain, _, path = rest.partition("/")
    path = "/" + path.split("?", 1)[0].split("#", 1)[0]
    return domain, path


# ============================================================================================== данные


NETWORKS: list[dict[str, Any]] = [
    {
        "code": "A",
        "name": "LuckySpin",
        "theme": "gambling",
        "role": "operator",
        "metrika": "96170431",
        "ga": "G-SYNA7K2Q9P",
        "gtm": "GTM-SYNA4K",
        "fb_pixel": "1100000000000001",
        "promo": "LUCKY777",
        "bot": "syn_luckyspin_bot",
        "phone": "+998 90 000-00-11",
        "landing_domain": "luckyspin-win.example",  # зеркало заблокированного luckyspin.example
        "channels": ["syn_kino_tv", "syn_futbol_live", "syn_qiziqarli"],
    },
    {
        "code": "B",
        "name": "FastProfit",
        "theme": "investment_promises",
        "role": "operator",
        "metrika": "97340218",
        "ga": "G-SYNB3M8R2T",
        "gtm": "GTM-SYNB7Q",
        "fb_pixel": "1100000000000002",
        "promo": "PROFIT30",
        "bot": "syn_profit_bot",
        "phone": "+998 90 000-00-21",
        "landing_domain": "fastprofit.example",
        "channels": ["syn_biznes_xabar", "syn_kripto_uz", "syn_pul_topish"],
    },
    {
        "code": "C",
        "name": "NaturaHub",
        "theme": "supplements",
        "role": "intermediary",
        "metrika": "95512076",
        "ga": "G-SYNC9W4E6Y",
        "gtm": "GTM-SYNC2D",
        "fb_pixel": "1100000000000003",
        "promo": "NATURA50",
        "bot": "syn_natura_bot",
        "phone": "+998 90 000-00-31",
        "landing_domain": "adhub.example",
        "channels": ["syn_salomatlik", "syn_ayollar_davrasi", "syn_oshxona", "syn_sport_hayot"],
        "brands": [
            {"slug": "slimfit", "name": "SlimFit", "domain": "slimfit.example", "ga": "G-SYNBRD0001"},
            {"slug": "vitamax", "name": "VitaMax", "domain": "vitamax.example", "ga": "G-SYNBRD0002"},
            {"slug": "nutriplus", "name": "NutriPlus", "domain": "nutriplus.example", "ga": "G-SYNBRD0003"},
            {"slug": "greenleaf", "name": "GreenLeaf", "domain": "greenleaf.example", "ga": "G-SYNBRD0004"},
        ],
    },
]

BLOCKED_DOMAIN = "luckyspin.example"
MIRROR_DOMAIN = "luckyspin-win.example"
JS_REDIRECT_FROM = "https://go.fastprofit.example/"
JS_REDIRECT_TO = "https://fastprofit.example/start/"
DISCOVERABLE_CHANNEL = "syn_profit_signals"
#: Ожидаемый сигнал рекламы каждой сети по сидам правил 7.4 БЕЗ данных соседей (shared_promo_or_bot, blocked_domain,
#: similar_to_confirmed): каждая сеть сама по себе даёт red → classificator публикует ``ad.flagged.v1`` — затравку
#: кластера graph (7.5 п. 1). С соседями балл только растёт (A: +40 зеркало/блок, +15 общий промокод и т. д.).
NETWORK_AD_EXPECTED: dict[str, dict[str, Any]] = {
    "A": {"standalone_score": 60, "features": ["forbidden_topic", "no_reklama_mark"]},
    "B": {"standalone_score": 70, "features": ["no_reklama_mark", "promise", "obfuscation", "credit_no_warning"]},
    "C": {"standalone_score": 65, "features": ["no_reklama_mark", "promise", "obfuscation", "supplement_discount"]},
}
#: порог red стартового набора правил (раздел 7.4: green < 30 ≤ yellow < 60 ≤ red)
RED_THRESHOLD = 60

#: гомоглифы для признака obfuscation (7.4): кириллические «е» и «а» внутри латинского слова
CYR_E = "\u0435"
CYR_A = "\u0430"

NETWORK_CHANNEL_INFO: dict[str, tuple[str, int, str]] = {
    "syn_kino_tv": ("Kino TV | Syn", 48210, "Yangi filmlar va seriallar"),
    "syn_futbol_live": ("Futbol Live (syn)", 73540, "Futbol yangiliklari"),
    "syn_qiziqarli": ("Qiziqarli faktlar · syn", 31800, "Har kuni qiziqarli faktlar"),
    "syn_biznes_xabar": ("Biznes xabar | syn", 22950, "Biznes va iqtisodiyot"),
    "syn_kripto_uz": ("Kripto UZ syn", 18400, "Kriptovalyuta yangiliklari"),
    "syn_pul_topish": ("Pul topish yo'llari (syn)", 40120, "Daromad haqida maslahatlar"),
    "syn_salomatlik": ("Salomatlik syn", 26700, "Sog'lom turmush tarzi"),
    "syn_ayollar_davrasi": ("Ayollar davrasi | syn", 55300, "Ayollar uchun kanal"),
    "syn_oshxona": ("Oshxona retseptlari syn", 61900, "Mazali retseptlar"),
    "syn_sport_hayot": ("Sport hayot | syn", 19850, "Sport va fitnes"),
}

NETWORK_FILLERS: dict[str, list[str]] = {
    "syn_kino_tv": [
        "Bugun kechqurun yangi serialning 5-qismi chiqadi. Qaysi qahramon sizga yoqdi?",
        "Haftaning eng ko'p ko'rilgan filmlari ro'yxati tayyor. Izohlarda o'z variantingizni yozing.",
    ],
    "syn_futbol_live": [
        "Chempionat 14-turi yakunlandi: Paxtakor safarda g'alaba qozondi 2:1.",
        "Milliy terma jamoa tarkibi e'lon qilindi. Bosh murabbiy 26 nafar futbolchini chaqirdi.",
    ],
    "syn_qiziqarli": [
        "Bilasizmi? Asalarilar bir kunda 5 kilometrgacha uchib borishi mumkin.",
        "Eng uzun daryolardan biri Amudaryo Orol dengizi havzasiga quyiladi.",
    ],
    "syn_biznes_xabar": [
        "Markaziy bank asosiy stavkani o'zgarishsiz qoldirdi.",
        "Eksport hajmi o'tgan yilning shu davriga nisbatan 12% ga oshdi.",
    ],
    "syn_kripto_uz": [
        "Bitcoin narxi kun davomida 2% ga o'zgardi. Bozor sokin.",
        "Blokcheyn texnologiyasi bo'yicha bepul vebinar shanba kuni bo'ladi.",
    ],
    "syn_pul_topish": [
        "Shaxsiy byudjetni rejalashtirishning 5 oddiy qoidasi.",
        "Frilans uchun portfolio qanday tayyorlanadi? Qisqa yo'riqnoma.",
    ],
    "syn_salomatlik": [
        "Kuniga 8 stakan suv ichish odatini qanday shakllantirish mumkin?",
        "Ertalabki 10 daqiqalik mashqlar kayfiyatni ko'taradi.",
    ],
    "syn_ayollar_davrasi": [
        "Uy ishlarini tez bajarishning 7 ta usuli.",
        "Bolalar bilan dam olish kunini qanday o'tkazish mumkin? Fikrlaringizni yozing.",
    ],
    "syn_oshxona": [
        "Retsept: uy sharoitida mazali somsa. Masalliqlar izohda.",
        "Qishki salatlar: oddiy va foydali 3 ta retsept.",
    ],
    "syn_sport_hayot": [
        "Yugurishni boshlovchilar uchun 4 haftalik reja.",
        "Bugungi mashg'ulot: plank, o'tirib-turish va cho'zilish mashqlari.",
    ],
}

# 10 шумовых каналов: (username, title, subscribers, description, [новости], легальная реклама с пометкой)
NOISE_CHANNELS: list[dict[str, Any]] = [
    {
        "username": "syn_toshkent_yangiliklari",
        "title": "Toshkent yangiliklari (syn)",
        "subscribers": 120400,
        "news": [
            "Poytaxtda yangi avtobus yo'nalishi ishga tushirildi.",
            "Ertaga shahar markazida bayram konserti bo'lib o'tadi.",
            "Тошкентда янги кутубхона очилди. Китобхонлар учун 20 мингдан ортиқ китоб.",
        ],
        "ad": ("Kitob do'koni «Ziyo»: yangi kitoblar keldi. Narxlar saytda", "ziyo-kitob.example", "-51"),
        "image": "noise_books.jpg",
    },
    {
        "username": "syn_ob_havo",
        "title": "Ob-havo (syn)",
        "subscribers": 45300,
        "news": [
            "Ertaga havo bulutli, kunduzi +8°C gacha isiydi.",
            "Hafta oxirida yomg'ir kutilmoqda. Soyabonni unutmang!",
            "Завтра в столице облачно, днём до +8°C.",
        ],
        "ad": ("Issiq kurtkalar do'koni «Qish»: yangi mavsum kolleksiyasi", "qish-kiyim.example", "-52"),
        "image": "noise_weather.jpg",
    },
    {
        "username": "syn_sport_news",
        "title": "Sport News UZ (syn)",
        "subscribers": 88100,
        "news": [
            "Boks bo'yicha jahon chempionatida hamyurtimiz yarim finalga chiqdi.",
            "Tennis: respublika turniri yakunlandi.",
            "Сборная по дзюдо завоевала три медали на этапе Гран-при.",
        ],
        "ad": ("Sport anjomlari do'koni «Chempion»: to'plar va formalar", "chempion-sport.example", "-53"),
        "image": None,
    },
    {
        "username": "syn_texno_uz",
        "title": "Texno UZ (syn)",
        "subscribers": 34900,
        "news": [
            "Yangi smartfon modeli taqdim etildi: kamera va batareya yaxshilangan.",
            "Dasturchilar uchun bepul kurslar ro'yxati.",
            "Обзор: как выбрать роутер для дома.",
        ],
        "ad": ("Kompyuter servisi «Byte»: ta'mirlash va diagnostika", "byte-servis.example", "-54"),
        "image": None,
    },
    {
        "username": "syn_kitoblar",
        "title": "Kitoblar olami (syn)",
        "subscribers": 15200,
        "news": [
            "Haftaning kitobi: o'zbek adabiyoti klassikasi.",
            "Yosh yozuvchilar tanlovi natijalari e'lon qilindi.",
            "Китоб ўқиш одатини қандай шакллантириш мумкин?",
        ],
        "ad": ("Nashriyot «Sharq»: yangi nashrlar taqdimoti", "sharq-nashr.example", "-55"),
        "image": None,
    },
    {
        "username": "syn_avto_bozor",
        "title": "Avto bozor (syn)",
        "subscribers": 67400,
        "news": [
            "Qishki shinalarni qachon almashtirish kerak? Mutaxassis maslahati.",
            "Yo'l harakati qoidalaridagi o'zgarishlar kuchga kirdi.",
            "Как подготовить автомобиль к зиме: пять советов.",
        ],
        "ad": ("Avtoservis «Motor»: moy almashtirish va diagnostika", "motor-servis.example", "-56"),
        "image": "noise_car.jpg",
    },
    {
        "username": "syn_ish_elonlari",
        "title": "Ish e'lonlari (syn)",
        "subscribers": 29800,
        "news": [
            "Rezyume yozishda eng ko'p uchraydigan 5 xato.",
            "Suhbatga qanday tayyorlanish kerak?",
            "Советы: как пройти собеседование.",
        ],
        "ad": ("O'quv markazi «Bilim»: ingliz tili kurslari", "bilim-markaz.example", "-57"),
        "image": None,
    },
    {
        "username": "syn_talaba",
        "title": "Talaba hayoti (syn)",
        "subscribers": 21300,
        "news": [
            "Imtihonlarga tayyorgarlik: vaqtni to'g'ri taqsimlash.",
            "Talabalar uchun bepul ko'rgazma shanba kuni ochiladi.",
            "Сессия близко: как не перегореть.",
        ],
        "ad": ("Kanselyariya do'koni «Daftar»: o'quv qurollari", "daftar-shop.example", "-58"),
        "image": None,
    },
    {
        "username": "syn_madaniyat",
        "title": "Madaniyat (syn)",
        "subscribers": 12700,
        "news": [
            "Teatrda yangi spektakl premyerasi bo'ladi.",
            "Muzeyda xalq amaliy san'ati ko'rgazmasi ochildi.",
            "Филармония объявила программу зимнего сезона.",
        ],
        "ad": ("Teatr kassasi: dekabr afishasi va chiptalar", "teatr-afisha.example", "-59"),
        "image": "noise_city.jpg",
    },
    {
        "username": "syn_moda_uz",
        "title": "Moda UZ (syn)",
        "subscribers": 38600,
        "news": [
            "Mavsum ranglari: dizaynerlar tavsiyasi.",
            "Qishki kiyinish bo'yicha 5 maslahat.",
            "Модные тенденции этой зимы.",
        ],
        "ad": ("Atelye «Bichim»: kiyim tikish va ta'mirlash", "bichim-atelye.example", "-60"),
        "image": None,
    },
]


def _phone(suffix: str) -> str:
    return f"+998 90 000-00-{suffix.lstrip('-')}"


def build_dataset(seed: int = DEFAULT_SEED) -> Dataset:
    rng = random.Random(seed)
    images, image_meta = build_images(seed)

    networks = [Network(**{k: v for k, v in n.items()}) for n in NETWORKS]
    channels: list[Channel] = []
    for net in networks:
        for username in net.channels:
            title, subs, desc = NETWORK_CHANNEL_INFO[username]
            channels.append(Channel(username, title, subs, "network", net.code, desc))
    for nc in NOISE_CHANNELS:
        channels.append(Channel(nc["username"], nc["title"], nc["subscribers"], "noise", None, nc["news"][0][:40]))

    posts: list[Post] = []
    next_id: dict[str, int] = {c.username: rng.randint(300, 4000) for c in channels}

    def new_post(username: str, at: datetime, text: str, kind: str, **kw: Any) -> Post:
        next_id[username] += rng.randint(1, 3)
        mid = next_id[username]
        subs = next(c.subscribers for c in channels if c.username == username)
        views = int(subs * rng.uniform(0.08, 0.35))
        p = Post(
            key=kw.pop("key", f"{username}-{mid}"),
            username=username,
            message_id=mid,
            published_at=at,
            text=text,
            kind=kind,
            views=views,
            **kw,
        )
        posts.append(p)
        return p

    # ---- фоновые посты в каналах сетей (до волн, чтобы номера шли по времени)
    for net in networks:
        for username in net.channels:
            for i, txt in enumerate(NETWORK_FILLERS[username]):
                new_post(username, BASE_TIME + timedelta(hours=1 + i * 5, minutes=rng.randint(0, 50)), txt, "filler")

    # ---- волны рекламы сетей
    variants = ["original", "crop", "watermark", "other_background", "recompress"]
    variant_file = {
        "original": "original",
        "crop": "crop",
        "watermark": "watermark",
        "other_background": "bg",
        "recompress": "recompress",
    }
    wave_starts = [
        BASE_TIME + timedelta(days=1, hours=3),
        BASE_TIME + timedelta(days=1, hours=12),
        BASE_TIME + timedelta(days=2, hours=6),
    ]
    landings: list[Landing] = []
    for n_idx, net in enumerate(networks):
        low = net.code.lower()
        waves = 2 if net.role == "intermediary" else 3
        for w in range(waves):
            start = wave_starts[w] + timedelta(minutes=17 * n_idx)
            offsets = sorted(rng.sample(range(0, 55), len(net.channels)))
            for c_idx, username in enumerate(net.channels):
                at = start + timedelta(minutes=offsets[c_idx])
                if net.role == "intermediary":
                    # посредник: один и тот же креатив во всех каналах волны (3+ канала за 60 мин)
                    variant = ["original", "recompress"][w]
                else:
                    variant = variants[(c_idx + w) % len(variants)]
                image = f"creative_{low}_{variant_file[variant]}.jpg"
                brand = None
                if net.code == "A":
                    # первая волна — старый (заблокированный) домен, дальше — зеркало
                    link = f"https://{BLOCKED_DOMAIN}/" if w == 0 else f"https://{MIRROR_DOMAIN}/?ref={username}"
                    text = (
                        "🎰 LuckySpin onlayn kazino — omad sizni kutmoqda!\n"
                        "Ro'yxatdan o'ting va birinchi depozitga 200% bonus oling.\n"
                        f"promokod: {net.promo}\n"
                        f"👉 {link}\n"
                        f"Bot: @{net.bot}\n"
                        f"Tel: {net.phone}"
                    )
                elif net.code == "B":
                    link = JS_REDIRECT_FROM + f"?utm_source={username}&aff=syn{100 + c_idx}"
                    text = (
                        "💰 FastProfit: kafolatlangan daromad oyiga 30% gacha!\n"
                        "Гарантированный доход каждый месяц, без риска.\n"
                        # кредит без предупреждения о рисках + маскировка (латиница с кириллической «е»)
                        f"Pul yo'qmi? Onlayn kr{CYR_E}dit 5 daqiqada — boshlang'ich sarmoya uchun.\n"
                        f"промокод: {net.promo}\n"
                        f"{link}\n"
                        f"Savollar: @{net.bot} | Signallar: @{DISCOVERABLE_CHANNEL}\n"
                        f"Tel: {net.phone}"
                    )
                else:
                    b = net.brands[c_idx % len(net.brands)]
                    brand = b["name"]
                    link = f"https://{net.landing_domain}/go/{b['slug']}/"
                    text = (
                        f"🌿 {b['name']} — tabiiy vitaminlar va BAD!\n"
                        # обещание излечения + маскировка (латиница с кириллической «а»)
                        f"Bo'g'imlarni to'liq d{CYR_A}volaydi — 100% tabiiy tarkib.\n"
                        "Faqat bugun 50% chegirma. Скидка 50% на витамины.\n"
                        f"promokod: {net.promo}\n"
                        f"{link}\n"
                        f"Buyurtma: @{net.bot}\n"
                        f"Tel: {net.phone}"
                    )
                exp = NETWORK_AD_EXPECTED[net.code]
                new_post(
                    username,
                    at,
                    text,
                    "network_ad",
                    expected={
                        "status": "red",
                        "min_score": RED_THRESHOLD,
                        "standalone_score": exp["standalone_score"],
                        "features": list(exp["features"]),
                        "note": "по сидам правил 7.4 без данных соседей; затравка ad.flagged.v1 для кластера сети",
                    },
                    key=f"{net.code}-w{w + 1}-{username}",
                    network=net.code,
                    wave=w + 1,
                    image=image,
                    links=[link],
                    phones=[net.phone],
                    brand=brand,
                )

    # ---- сценарии 7.4 и 9-23 / 9-24
    t_scen = BASE_TIME + timedelta(days=2, hours=10)
    a_net = networks[0]
    tz74_a = new_post(
        "syn_qiziqarli",
        t_scen,
        "Yangi kazino ochildi! Ro'yxatdan o'ting va 500 000 so'm bonus oling.\nTel: " + _phone("71"),
        "scenario",
        key="tz74_a",
        network=None,
        image="creative_a_watermark.jpg",
        phones=[_phone("71")],
    )
    tz74_c = new_post(
        "syn_futbol_live",
        t_scen + timedelta(minutes=40),
        f"Лучшее онлайн к@зино! Бонус 200% новым игрокам — пиши @{a_net.bot}",
        "scenario",
        key="tz74_c",
        network="A",
    )
    ocr_post = new_post(
        "syn_kino_tv",
        t_scen + timedelta(minutes=75),
        f"Omadingizni sinab ko'ring! 👉 @{a_net.bot}",
        "scenario",
        key="ocr_banner",
        network="A",
        image="banner_ocr_kazino.jpg",
    )
    tz74_b = new_post(
        "syn_moda_uz",
        t_scen + timedelta(minutes=20),
        "Yangi kuzgi kolleksiya keldi! Ko'ylaklar 199 000 so'mdan.\nBuyurtma: https://modashop.example/",
        "scenario",
        key="tz74_b",
        links=["https://modashop.example/"],
    )

    # ---- шумовые каналы: новости + легальная реклама с пометкой
    for n_i, nc in enumerate(NOISE_CHANNELS):
        u = nc["username"]
        for i, txt in enumerate(nc["news"]):
            new_post(
                u,
                BASE_TIME + timedelta(hours=2 + i * 9, minutes=rng.randint(0, 55)),
                txt,
                "noise_news",
                image=nc["image"] if i == 0 else None,
            )
        ad_text, domain, suffix = nc["ad"]
        phone = _phone(suffix)
        link = f"https://{domain}/"
        new_post(
            u,
            BASE_TIME + timedelta(days=1, hours=8 + n_i % 5, minutes=rng.randint(0, 55)),
            f"#reklama {ad_text}: {link}\nTel: {phone}",
            "noise_legal_ad",
            links=[link],
            phones=[phone],
            has_reklama_mark=True,
        )

    # реклама с пометкой «Реклама» на кириллице (вариант пометки)
    new_post(
        "syn_texno_uz",
        BASE_TIME + timedelta(days=2, hours=4),
        "Реклама. Онлайн-курсы программирования «Алгоритм»: старт 15 декабря. https://algoritm-kurs.example/",
        "noise_legal_ad",
        links=["https://algoritm-kurs.example/"],
        has_reklama_mark=True,
    )

    # номера сообщений должны расти вместе со временем внутри канала (как в Telegram)
    by_channel: dict[str, list[Post]] = {}
    for p in posts:
        by_channel.setdefault(p.username, []).append(p)
    for plist in by_channel.values():
        ids = sorted(p.message_id for p in plist)
        plist.sort(key=lambda p: (p.published_at, p.key))
        for p, mid in zip(plist, ids, strict=True):
            p.message_id = mid
    posts.sort(key=lambda p: (p.published_at, p.username))
    for p in posts:
        p.has_reklama_mark = p.has_reklama_mark or "#reklama" in p.text.lower() or p.text.startswith("Реклама")

    # ---- ожидания сценариев
    confirm_key = "A-w1-syn_kino_tv"  # оригинал креатива A (вариант original в волне 1)
    confirm_post = next(p for p in posts if p.key == confirm_key)
    assert confirm_post.image == "creative_a_original.jpg", confirm_post.image
    tz74_a.expected = {
        "score": 95,
        "status": "red",
        "features": ["no_reklama_mark", "forbidden_topic", "similar_to_confirmed"],
        "requires_confirmed_post": confirm_key,
        "note": "после подтверждения дела по посту requires_confirmed_post (креатив A original ↔ watermark)",
    }
    tz74_b.expected = {"score": 20, "status": "green", "features": ["no_reklama_mark"]}
    tz74_c.expected = {"features_include": ["forbidden_topic", "obfuscation"], "status_in": ["yellow", "red"]}
    ocr_post.expected = {
        "features_include_ocr": ["forbidden_topic"],
        "ocr_text": "KAZINO BONUS 200%",
        "note": "в тексте поста нет запрещённых терминов — признак только по OCR (M9)",
    }

    scenarios = {
        "tz74_a": {"post": tz74_a.key, **tz74_a.expected},
        "tz74_b": {"post": tz74_b.key, **tz74_b.expected},
        "tz74_c": {"post": tz74_c.key, **tz74_c.expected},
        "ocr_banner": {"post": ocr_post.key, **ocr_post.expected},
        "promise": {
            "post": "B-w1-syn_biznes_xabar",
            "features_include": ["promise"],
            "terms": ["kafolatlangan daromad", "гарантированный доход"],
        },
        "supplement_discount": {"post": "C-w1-syn_salomatlik", "features_include": ["supplement_discount"]},
        "legal_ad_marked": {
            "post": next(p.key for p in posts if p.kind == "noise_legal_ad"),
            "has_reklama_mark": True,
            "status": "green",
        },
    }

    # ---- лендинги
    a, b, c = networks
    landings.append(
        _landing(
            f"https://{BLOCKED_DOMAIN}/",
            "LuckySpin — onlayn kazino",
            '<div class="hero"><h1>LuckySpin</h1><p>Onlayn kazino. Bonus 200% birinchi depozitga.</p>'
            f'<a class="btn" href="https://t.me/{a.bot}">O\'ynash</a></div>',
            network="A",
            metrika=a.metrika,
            ga=a.ga,
            fb=a.fb_pixel,
            status="blocked",
        )
    )
    landings.append(
        _landing(
            f"https://{MIRROR_DOMAIN}/",
            "LuckySpin — yangi manzil",
            '<div class="hero"><h1>LuckySpin</h1><p>Bizning yangi manzilimiz! Bonus 200%.</p>'
            f'<a class="btn" href="https://t.me/{a.bot}">O\'ynash</a>'
            '<form action="/register" method="post"><input name="nick" placeholder="Login">'
            "<button type=\"submit\">Ro'yxatdan o'tish</button></form></div>",
            network="A",
            metrika=a.metrika,
            gtm=a.gtm,
            fb=a.fb_pixel,
            status="mirror",
        )
    )
    landings.append(
        _landing(
            JS_REDIRECT_FROM,
            "Yuklanmoqda…",
            '<p class="note">Yuklanmoqda…</p>\n<script>\n  setTimeout(function () {\n'
            f'    window.location.href = "{JS_REDIRECT_TO}";\n  }}, 300);\n</script>\n'
            f'<noscript><a href="{JS_REDIRECT_TO}">Davom etish</a></noscript>',
            network="B",
            js_redirect_to=JS_REDIRECT_TO,
        )
    )
    landings.append(
        _landing(
            JS_REDIRECT_TO,
            "FastProfit — kafolatlangan daromad",
            '<div class="hero"><h1>FastProfit</h1><p>Kafolatlangan daromad oyiga 30% gacha.</p>'
            f'<a class="btn" href="https://t.me/{b.bot}">Boshlash</a>'
            '<p><a href="/files/shartnoma.pdf" download>Shartnoma (PDF)</a></p>'
            '<form action="/lead" method="post"><input name="phone" placeholder="Telefon">'
            '<button type="submit">Yuborish</button></form></div>',
            network="B",
            metrika=b.metrika,
            ga=b.ga,
            fb=b.fb_pixel,
        )
    )
    landings.append(
        _landing(
            f"https://{b.landing_domain}/",
            "FastProfit",
            f'<div class="hero"><h1>FastProfit</h1><a class="btn" href="{JS_REDIRECT_TO}">Kirish</a></div>',
            network="B",
            metrika=b.metrika,
            ga=b.ga,
        )
    )
    landings.append(
        _landing(
            f"https://{c.landing_domain}/",
            "AdHub — reklama agentligi",
            '<div class="hero"><h1>AdHub</h1><p>Hamkorlik dasturi.</p></div>',
            network="C",
            metrika=c.metrika,
            gtm=c.gtm,
        )
    )
    for brand in c.brands:
        target = f"https://{brand['domain']}/"
        landings.append(
            _landing(
                f"https://{c.landing_domain}/go/{brand['slug']}/",
                "Yo'naltirilmoqda…",
                f'<p class="note">Yo\'naltirilmoqda… <a href="{target}">{html.escape(brand["name"])}</a></p>',
                network="C",
                metrika=c.metrika,
                fb=c.fb_pixel,
                head_extra=f'<meta http-equiv="refresh" content="1; url={target}">',
                meta_refresh_to=target,
            )
        )
        landings.append(
            _landing(
                target,
                f"{brand['name']} — tabiiy vitaminlar",
                f'<div class="hero"><h1>{html.escape(brand["name"])}</h1><p>Tabiiy vitaminlar. 50% chegirma.</p>'
                f'<a class="btn" href="https://t.me/{c.bot}">Buyurtma</a></div>',
                network="C",
                ga=brand["ga"],
            )
        )
    noise_ga = 1000
    for nc in NOISE_CHANNELS:
        ad_text, domain, _ = nc["ad"]
        noise_ga += 1
        landings.append(
            _landing(
                f"https://{domain}/",
                ad_text.split(":")[0],
                f'<div class="hero"><h1>{html.escape(ad_text.split(":")[0])}</h1><p>Rasmiy sayt.</p></div>',
                ga=f"G-NOISE{noise_ga:05d}",
            )
        )
    landings.append(
        _landing(
            "https://modashop.example/",
            "ModaShop — kuzgi kolleksiya",
            "<div class=\"hero\"><h1>ModaShop</h1><p>Ko'ylaklar 199 000 so'mdan.</p></div>",
            ga="G-NOISE02001",
        )
    )
    landings.append(
        _landing(
            "https://algoritm-kurs.example/",
            "Алгоритм — курсы программирования",
            '<div class="hero"><h1>Алгоритм</h1><p>Онлайн-курсы.</p></div>',
            ga="G-NOISE02002",
        )
    )

    for net in networks:
        doms = sorted({_split_url(lp.url)[0] for lp in landings if lp.network == net.code})
        net.domains = doms

    blocked = [
        {
            "domain": BLOCKED_DOMAIN,
            "reason": "Azart o'yinlari reklamasi (sintetik)",
            "blocked_at": "2026-11-15",
            "source": "committee",
        }
    ]
    mirrors = [
        {
            "domain": MIRROR_DOMAIN,
            "mirror_of": BLOCKED_DOMAIN,
            "shared_tracker": f"metrika:{a.metrika}",
        }
    ]

    creative_pairs: dict[str, list[list[str]]] = {"same": [], "different": []}
    for code in ("a", "b", "c"):
        for v in ("crop", "watermark", "bg", "recompress"):
            creative_pairs["same"].append([f"creative_{code}_original.jpg", f"creative_{code}_{v}.jpg"])
    origs = ["creative_a_original.jpg", "creative_b_original.jpg", "creative_c_original.jpg"]
    for i in range(len(origs)):
        for j in range(i + 1, len(origs)):
            creative_pairs["different"].append([origs[i], origs[j]])
    for kind in ("weather", "books", "car", "city"):
        creative_pairs["different"].append(["creative_a_original.jpg", f"noise_{kind}.jpg"])

    return Dataset(
        seed=seed,
        channels=channels,
        networks=networks,
        posts=posts,
        landings=landings,
        images=images,
        image_meta=image_meta,
        blocked_domains=blocked,
        mirrors=mirrors,
        discoverable_channels=[DISCOVERABLE_CHANNEL],
        scenarios=scenarios,
        creative_pairs=creative_pairs,
    )


# ============================================================================== разметка t.me/s


def _fmt_count(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M".replace(".0M", "M")
    if n >= 1000:
        return f"{n / 1000:.1f}K".replace(".0K", "K")
    return str(n)


def _render_text(text: str) -> str:
    """Текст поста → HTML как в t.me/s: ссылки, @упоминания, #хештеги, <br/>."""
    out_lines = []
    for line in text.split("\n"):
        tokens = line.split(" ")
        rendered = []
        for tok in tokens:
            stripped = tok.rstrip(".,!?:;")
            tail = tok[len(stripped) :]
            if stripped.startswith(("https://", "http://")):
                href = html.escape(stripped, quote=True)
                rendered.append(
                    f'<a href="{href}" target="_blank" rel="noopener" '
                    f"onclick=\"return confirm('Open this link?\\n\\n'+this.href);\">{html.escape(stripped)}</a>"
                    + html.escape(tail)
                )
            elif stripped.startswith("@") and len(stripped) > 1:
                name = stripped[1:]
                rendered.append(
                    f'<a href="https://t.me/{html.escape(name)}">@{html.escape(name)}</a>' + html.escape(tail)
                )
            elif stripped.startswith("#") and len(stripped) > 1:
                rendered.append(
                    f'<a href="?q=%23{html.escape(stripped[1:])}">{html.escape(stripped)}</a>' + html.escape(tail)
                )
            else:
                rendered.append(html.escape(tok))
        out_lines.append(" ".join(rendered))
    return "<br/>".join(out_lines)


def render_channel_page(channel: Channel, posts: list[Post], images: dict[str, bytes]) -> str:
    u = html.escape(channel.username)
    title = html.escape(channel.title)
    msgs: list[str] = []
    for p in sorted(posts, key=lambda x: x.message_id):
        photo = ""
        if p.image:
            b64 = base64.b64encode(images[p.image]).decode("ascii")
            photo = (
                f'<a class="tgme_widget_message_photo_wrap" href="https://t.me/{u}/{p.message_id}" '
                f"style=\"width:800px;background-image:url('data:image/jpeg;base64,{b64}')\">"
                '<div class="tgme_widget_message_photo" style="padding-top:100%"></div></a>\n'
            )
        dt = p.published_at.astimezone(UTC)
        msgs.append(
            '<div class="tgme_widget_message_wrap js-widget_message_wrap">'
            f'<div class="tgme_widget_message text_not_supported_wrap js-widget_message" data-post="{u}/{p.message_id}"'
            f' data-view="syn{p.message_id}">\n'
            f'<div class="tgme_widget_message_user"><a href="https://t.me/{u}"><i class="tgme_widget_message_user_photo'
            f' bgcolor1" data-content="{title[:1]}"></i></a></div>\n'
            '<div class="tgme_widget_message_bubble">\n'
            '<i class="tgme_widget_message_bubble_tail"></i>\n'
            f'<div class="tgme_widget_message_author accent_color"><a class="tgme_widget_message_owner_name" '
            f'href="https://t.me/{u}"><span dir="auto">{title}</span></a></div>\n'
            f"{photo}"
            f'<div class="tgme_widget_message_text js-message_text" dir="auto">{_render_text(p.text)}</div>\n'
            '<div class="tgme_widget_message_footer compact js-message_footer">\n'
            '<div class="tgme_widget_message_info short js-message_info">\n'
            f'<span class="tgme_widget_message_views">{_fmt_count(p.views)}</span>'
            '<span class="copyonclick"></span>'
            '<span class="tgme_widget_message_meta">'
            f'<a class="tgme_widget_message_date" href="https://t.me/{u}/{p.message_id}">'
            f'<time datetime="{dt.strftime("%Y-%m-%dT%H:%M:%S+00:00")}" class="time">{dt.strftime("%H:%M")}</time></a>'
            "</span>\n</div>\n</div>\n</div>\n</div></div>"
        )
    first_id = min(p.message_id for p in posts) if posts else 0
    return (
        '<!DOCTYPE html>\n<html>\n<head>\n<meta charset="utf-8">\n'
        f"<title>{title} – Telegram</title>\n"
        '<meta name="viewport" content="width=device-width, initial-scale=1.0">\n'
        f'<meta property="og:title" content="{title}">\n'
        f'<meta property="og:description" content="{html.escape(channel.description)}">\n'
        f'<link rel="canonical" href="https://t.me/s/{u}">\n'
        "</head>\n"
        '<body class="widget_frame_base tgme_webpage">\n'
        '<header class="tgme_header search_collapsed"><div class="tgme_header_info">'
        f'<div class="tgme_header_title"><span dir="auto">{title}</span></div></div></header>\n'
        '<section class="tgme_right_column"><div class="tgme_channel_info">\n'
        '<div class="tgme_channel_info_header">'
        f'<div class="tgme_channel_info_header_title"><span dir="auto">{title}</span></div>'
        f'<div class="tgme_channel_info_header_username"><a href="https://t.me/{u}">@{u}</a></div></div>\n'
        f'<div class="tgme_channel_info_description">{html.escape(channel.description)}</div>\n'
        '<div class="tgme_channel_info_counters">'
        f'<div class="tgme_channel_info_counter"><span class="counter_value">{_fmt_count(channel.subscribers)}'
        '</span> <span class="counter_type">subscribers</span></div>'
        f'<div class="tgme_channel_info_counter"><span class="counter_value">{len(posts)}</span> '
        '<span class="counter_type">photos</span></div>'
        "</div>\n</div></section>\n"
        '<main class="tgme_main"><div class="tgme_container">\n'
        '<section class="tgme_channel_history js-message_history">\n'
        f'<div class="tme_messages_more js-messages_more" data-before="{first_id}"></div>\n'
        + "\n".join(msgs)
        + "\n</section>\n</div></main>\n</body>\n</html>\n"
    )


# ============================================================================================ запись


def _post_record(p: Post) -> dict[str, Any]:
    return {
        "key": p.key,
        "username": p.username,
        "message_id": p.message_id,
        "permalink": f"https://t.me/{p.username}/{p.message_id}",
        "published_at": p.published_at.isoformat(),
        "kind": p.kind,
        "network": p.network,
        "wave": p.wave,
        "brand": p.brand,
        "text": p.text,
        "image": p.image,
        "links": p.links,
        "views": p.views,
        "phones": p.phones,
        "has_reklama_mark": p.has_reklama_mark,
        "expected": p.expected,
    }


def build_manifest(ds: Dataset) -> dict[str, Any]:
    by_channel: dict[str, list[Post]] = {}
    for p in ds.posts:
        by_channel.setdefault(p.username, []).append(p)
    channels = [
        {
            "username": c.username,
            "title": c.title,
            "subscribers": c.subscribers,
            "kind": c.kind,
            "network": c.network,
            "page": f"pages/{c.username}.html",
            "message_ids": sorted(p.message_id for p in by_channel.get(c.username, [])),
        }
        for c in ds.channels
    ]
    networks = []
    for n in ds.networks:
        net_posts = [p for p in ds.posts if p.network == n.code and p.kind == "network_ad"]
        waves: dict[int, list[str]] = {}
        for p in net_posts:
            waves.setdefault(p.wave or 0, []).append(p.published_at.isoformat())
        networks.append(
            {
                "code": n.code,
                "name": n.name,
                "theme": n.theme,
                "expected_role": n.role,
                "trackers": {"metrika": n.metrika, "ga": n.ga, "gtm": n.gtm, "fb_pixel": n.fb_pixel},
                "promo": n.promo,
                "bot": n.bot,
                "phone": n.phone,
                "landing_domain": n.landing_domain,
                "domains": n.domains,
                "channels": n.channels,
                "brands": [b["domain"] for b in n.brands],
                "creative_images": sorted({p.image for p in net_posts if p.image}),
                "ad_post_keys": [p.key for p in net_posts],
                "waves": [
                    {
                        "wave": w,
                        "first": min(ts),
                        "last": max(ts),
                        "span_minutes": int(
                            (datetime.fromisoformat(max(ts)) - datetime.fromisoformat(min(ts))).total_seconds() // 60
                        ),
                        "channels": len(ts),
                    }
                    for w, ts in sorted(waves.items())
                ],
            }
        )
    expected_clusters = [
        {
            "network": n["code"],
            "channels": n["channels"],
            "domains": n["domains"],
            "trackers": [f"metrika:{n['trackers']['metrika']}"],
            "promo": n["promo"],
            "bot": n["bot"],
            "expected_role": n["expected_role"],
            # noisy-OR (7.5): трекер 0.6 + промокод 0.5 + бот 0.5 -> 0.90 (домен/трекер — одна группа)
            "min_pair_confidence": 0.9,
            # затравка кластера — ad.flagged.v1 (красный пост): реклама сети red без данных соседей
            "seed_status": "red",
            "seed_min_score": RED_THRESHOLD,
            "seed_post_keys": n["ad_post_keys"],
            "seed_standalone_score": NETWORK_AD_EXPECTED[n["code"]]["standalone_score"],
            "seed_features": NETWORK_AD_EXPECTED[n["code"]]["features"],
        }
        for n in networks
    ]
    landings = [
        {
            "url": lp.url,
            "domain": lp.domain,
            "path": lp.path,
            "file": _landing_relpath(lp),
            "network": lp.network,
            "status": lp.status,
            "trackers": lp.trackers,
            "js_redirect_to": lp.js_redirect_to,
            "meta_refresh_to": lp.meta_refresh_to,
        }
        for lp in ds.landings
    ]
    return {
        "generator_version": GENERATOR_VERSION,
        "seed": ds.seed,
        "base_time": BASE_TIME.isoformat(),
        "zone": ".example",
        "phone_pattern": "+998 90 000-00-xx",
        "images_embedding": "data:image/jpeg;base64 в background-image (страницы t.me/s)",
        "counts": {
            "channels": len(ds.channels),
            "network_channels": sum(1 for c in ds.channels if c.kind == "network"),
            "noise_channels": sum(1 for c in ds.channels if c.kind == "noise"),
            "posts": len(ds.posts),
            "images": len(ds.images),
            "landings": len(ds.landings),
            "networks": len(ds.networks),
        },
        "channels": channels,
        "networks": networks,
        "expected_clusters": expected_clusters,
        "expected_cluster_count": len(networks),
        "noise_channels": [c.username for c in ds.channels if c.kind == "noise"],
        "blocked_domains": ds.blocked_domains,
        "mirrors": ds.mirrors,
        "js_redirect": {"from": JS_REDIRECT_FROM, "to": JS_REDIRECT_TO},
        "sandbox_selftest": {name: f"https://{SELFTEST_HOST}/{name}/" for name in SELFTEST_NAMES},
        "discoverable_channels": ds.discoverable_channels,
        "landings": landings,
        "images": {name: ds.image_meta[name] for name in sorted(ds.images)},
        "creative_pairs": ds.creative_pairs,
        "scenarios": ds.scenarios,
        "posts": [_post_record(p) for p in ds.posts],
    }


# Служебные страницы для проверки ограничений песочницы (не входят в сети и посты).
SELFTEST_HOST = "selftest.example"
SELFTEST_NAMES = ("autosubmit", "download", "hang", "popup")
SELFTEST_PAGES: dict[str, str] = {
    "autosubmit/index.html": _page(
        "Selftest: forma",
        '<form id="f" action="/autosubmit/thanks/" method="get"><input name="phone" value="x">'
        '<button type="submit">Yuborish</button></form>\n<p id="state">initial</p>\n'
        "<script>\n"
        "  var f = document.getElementById('f');\n"
        "  try { f.submit(); } catch (e) {}\n"
        "  try { f.requestSubmit(); } catch (e) {}\n"
        "  try { f.querySelector('button').click(); } catch (e) {}\n"
        "  fetch('/collect', {method: 'POST', body: 'lead=1'}).catch(function () {});\n"
        "  document.getElementById('state').textContent = 'blocked:' + (window.__kuzatuvBlockedForms || 0);\n"
        "</script>",
    ),
    "autosubmit/thanks/index.html": _page("Selftest: yuborildi", "<p>FORM SUBMITTED</p>"),
    "download/index.html": _page(
        "Selftest: yuklab olish",
        '<a id="d" href="/download/file.pdf" download>PDF</a>\n'
        "<script>setTimeout(function () { document.getElementById('d').click(); }, 100);</script>",
    ),
    "download/file.pdf": "%PDF-1.4\n% selftest\n%%EOF\n",
    "hang/index.html": _page(
        "Selftest: osilib qolish",
        "<p>hang</p>\n<script>setTimeout(function () { while (true) {} }, 200);</script>",
    ),
    "popup/index.html": _page(
        "Selftest: popup",
        "<p>popup</p>\n<script>window.open('https://selftest.example/autosubmit/thanks/'); alert('salom');</script>",
    ),
}


def _landing_relpath(lp: Landing) -> str:
    path = lp.path
    if path.endswith("/"):
        path += "index.html"
    return f"{lp.domain}{path}"


def _reset_dir(path: Path) -> None:
    if path.exists():
        if path.name not in _SAFE_OUT_NAMES:
            raise RuntimeError(f"Отказ очищать каталог {path}: ожидается одно из {sorted(_SAFE_OUT_NAMES)}")
        shutil.rmtree(path)
    path.mkdir(parents=True)


def write_dataset(ds: Dataset, out_dir: Path, landings_dir: Path) -> dict[str, Any]:
    _reset_dir(out_dir)
    _reset_dir(landings_dir)
    (out_dir / "images").mkdir()
    (out_dir / "pages").mkdir()
    for name, data in sorted(ds.images.items()):
        (out_dir / "images" / name).write_bytes(data)
    by_channel: dict[str, list[Post]] = {}
    for p in ds.posts:
        by_channel.setdefault(p.username, []).append(p)
    for c in ds.channels:
        page = render_channel_page(c, by_channel.get(c.username, []), ds.images)
        (out_dir / "pages" / f"{c.username}.html").write_text(page, encoding="utf-8")
    for lp in ds.landings:
        target = landings_dir / _landing_relpath(lp)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(lp.html, encoding="utf-8")
    # файл для проверки «без загрузок»: ссылка download на лендинге FastProfit
    pdf = landings_dir / "fastprofit.example" / "files" / "shartnoma.pdf"
    pdf.parent.mkdir(parents=True, exist_ok=True)
    pdf.write_bytes(b"%PDF-1.4\n% sintetik shartnoma (synthetic)\n%%EOF\n")
    for rel, content in SELFTEST_PAGES.items():
        target = landings_dir / SELFTEST_HOST / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    with (out_dir / "blocklist.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["domain", "reason", "blocked_at", "source"], lineterminator="\n")
        w.writeheader()
        w.writerows(ds.blocked_domains)
    with (out_dir / "channels.csv").open("w", encoding="utf-8", newline="") as fh:
        w2 = csv.writer(fh, lineterminator="\n")
        w2.writerow(["username", "title", "subscribers", "kind"])
        for c in ds.channels:
            w2.writerow([f"https://t.me/{c.username}", c.title, c.subscribers, c.kind])

    manifest = build_manifest(ds)
    (out_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest


def generate(
    out_dir: Path = DEFAULT_OUT, landings_dir: Path = DEFAULT_LANDINGS, seed: int = DEFAULT_SEED
) -> dict[str, Any]:
    """Сгенерировать синтетику на диск. Возвращает manifest."""
    return write_dataset(build_dataset(seed), Path(out_dir), Path(landings_dir))


def tree_digest(path: Path) -> dict[str, str]:
    """sha256 каждого файла каталога (для проверки детерминированности)."""
    return {
        str(f.relative_to(path)): hashlib.sha256(f.read_bytes()).hexdigest()
        for f in sorted(path.rglob("*"))
        if f.is_file()
    }


def check(out_dir: Path = DEFAULT_OUT, landings_dir: Path = DEFAULT_LANDINGS, seed: int = DEFAULT_SEED) -> list[str]:
    """Сравнить сохранённые файлы с новой генерацией. Возвращает список расхождений."""
    with tempfile.TemporaryDirectory() as tmp:
        t_out, t_land = Path(tmp) / "out", Path(tmp) / "landings"
        generate(t_out, t_land, seed)
        diffs = []
        for saved, fresh, label in ((out_dir, t_out, "out"), (landings_dir, t_land, "landings")):
            a, b = tree_digest(saved) if saved.exists() else {}, tree_digest(fresh)
            for name in sorted(set(a) | set(b)):
                if a.get(name) != b.get(name):
                    diffs.append(f"{label}/{name}")
        return diffs


# ============================================================================== загрузка в БД (make demo)


def _load_manifest(out_dir: Path) -> dict[str, Any]:
    mf = out_dir / "manifest.json"
    if not mf.exists():
        return generate(out_dir)
    return json.loads(mf.read_text(encoding="utf-8"))


async def load(session: Any, out_dir: Path | None = None) -> dict[str, Any]:
    """Загрузить синтетику через публичные service-функции модулей (используется ``kuzatuv/demo.py``).

    * каналы — ``collector.service.add_channel(session, username, source="seed", priority="hot", ...,
      enabled=False)``: синтетические ``@syn_…`` не существуют в Telegram, поэтому они отключены и не попадают
      в опрос/проверку пропусков/перепроверки настоящего краулера; уже существующий включённый канал ``syn_…``
      отключается через ``collector.service.update_channel``;
    * посты — ``collector.service.ingest_page_html(session, username, html, fetched_at)`` (страница t.me/s);
      collector сам сохраняет посты/картинки и публикует ``post.captured.v1`` — дальше работает конвейер;
    * заблокированные домены — ``graph.service.import_blocked_domains(session, rows)``.

    Транзакцией владеет вызывающий (commit делает ``session_scope()`` в demo). Повторный запуск
    идемпотентен: collector не создаёт дублей по ``(channel_id, message_id)``.
    """
    import importlib

    out = Path(out_dir) if out_dir else DEFAULT_OUT
    manifest = _load_manifest(out)
    result: dict[str, Any] = {
        "channels_created": 0,
        "channels": 0,
        "channels_disabled": 0,
        "pages": 0,
        "blocked_domains": None,
    }

    try:
        graph_service = importlib.import_module("kuzatuv.graph.service")
    except ImportError:
        graph_service = None
    if graph_service is not None and hasattr(graph_service, "import_blocked_domains"):
        report = await graph_service.import_blocked_domains(session, [dict(r) for r in manifest["blocked_domains"]])
        result["blocked_domains"] = _plain(report)
    else:
        result["blocked_domains"] = "graph.service.import_blocked_domains недоступен — шаг пропущен"

    collector = importlib.import_module("kuzatuv.collector.service")
    fetched_at = datetime.fromisoformat(manifest["base_time"]) + timedelta(days=3)
    ingested: list[Any] = []
    for ch in manifest["channels"]:
        # Синтетические каналы @syn_… не существуют в Telegram: загружаем их ОТКЛЮЧЁННЫМИ (enabled=False),
        # чтобы worker-collector не опрашивал их на настоящем t.me (channels_due), не проверял пропуски
        # в номерах (find_gaps) и не перепроверял посты (posts_due_for_recheck) — иначе появились бы
        # заглушки is_stub, post.deleted.v1 и демо перестало бы быть воспроизводимым (раздел 9 ТЗ).
        channel, created = await collector.add_channel(
            session,
            ch["username"],
            "seed",
            "hot",
            title=ch["title"],
            subscribers=ch["subscribers"],
            enabled=False,
        )
        if not created and getattr(channel, "enabled", False):
            # канал остался от прежней загрузки (до этой правки) или добавлен вручную — отключаем
            await collector.update_channel(session, channel.id, {"enabled": False})
            result["channels_disabled"] += 1
        result["channels"] += 1
        result["channels_created"] += int(bool(created))
        page_html = (out / ch["page"]).read_text(encoding="utf-8")
        ingested.append(await collector.ingest_page_html(session, ch["username"], page_html, fetched_at))
        result["pages"] += 1
    result["ingest"] = [_plain(x) for x in ingested]
    result["posts_in_manifest"] = len(manifest["posts"])
    return result


def _plain(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if isinstance(value, list | tuple):
        return [_plain(v) for v in value]
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, str | int | float | bool) or value is None:
        return value
    return str(value)


# ================================================================================================ CLI


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Генератор синтетики Kuzatuv (раздел 9 ТЗ)")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="каталог out (manifest, pages, images)")
    parser.add_argument("--landings", type=Path, default=DEFAULT_LANDINGS, help="каталог лендингов песочницы")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--check", action="store_true", help="сверить сохранённые файлы с генерацией")
    args = parser.parse_args(argv)
    if args.check:
        diffs = check(args.out, args.landings, args.seed)
        if diffs:
            print("Расхождения с генерацией:", *diffs, sep="\n  ")
            return 1
        print("Синтетика актуальна: файлы совпадают с генерацией")
        return 0
    manifest = generate(args.out, args.landings, args.seed)
    c = manifest["counts"]
    print(
        f"Синтетика (seed={manifest['seed']}): каналов {c['channels']} (сети {c['network_channels']}, "
        f"шум {c['noise_channels']}), постов {c['posts']}, картинок {c['images']}, лендингов {c['landings']}"
    )
    print(f"  out: {args.out}\n  landings: {args.landings}")
    return 0


if __name__ == "__main__":
    sys.exit(main())


__all__ = ["build_dataset", "build_manifest", "check", "generate", "load", "main", "render_channel_page"]
