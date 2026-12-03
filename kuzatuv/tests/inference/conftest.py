"""Фикстуры тестов inference: сгенерированные Pillow картинки-креативы и их варианты."""

from __future__ import annotations

import io
import random
from collections.abc import Callable, Iterator
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw, ImageFont


def _font(size: int) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    return ImageFont.load_default(size=size)


def to_bytes(img: Image.Image, fmt: str = "PNG", quality: int = 95) -> bytes:
    buf = io.BytesIO()
    img.save(buf, fmt, quality=quality)
    return buf.getvalue()


def make_banner(
    bg: tuple[int, int, int],
    fg: tuple[int, int, int],
    accent: tuple[int, int, int],
    title: str,
    subtitle: str,
    seed: int,
    size: tuple[int, int] = (800, 600),
) -> Image.Image:
    """Рекламный баннер: градиент, круги, плашка с заголовком."""
    rnd = random.Random(seed)
    w, h = size
    img = Image.new("RGB", size, bg)
    draw = ImageDraw.Draw(img)
    for y in range(h):
        t = y / (h * 1.5)
        draw.line([(0, y), (w, y)], fill=tuple(int(bg[k] * (1 - t) + accent[k] * t) for k in range(3)))
    for _ in range(6):
        x, y, s = rnd.randint(0, w - 100), rnd.randint(0, h - 100), rnd.randint(40, 160)
        draw.ellipse([x, y, x + s, y + s], fill=accent, outline=fg, width=4)
    draw.rectangle([60, h // 3, w - 60, 2 * h // 3], fill=fg)
    draw.text((90, h // 3 + 30), title, fill=bg, font=_font(72))
    draw.text((90, h // 3 + 120), subtitle, fill=accent, font=_font(40))
    return img


def make_chart(seed: int, size: tuple[int, int] = (800, 600)) -> Image.Image:
    """Совсем другой тип картинки: белый фон, оси и столбчатая диаграмма."""
    rnd = random.Random(seed)
    w, h = size
    img = Image.new("RGB", size, (255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.line([(60, h - 60), (w - 40, h - 60)], fill=(0, 0, 0), width=3)
    draw.line([(60, 40), (60, h - 60)], fill=(0, 0, 0), width=3)
    for i in range(10):
        bh = rnd.randint(50, h - 140)
        x = 90 + i * 68
        draw.rectangle([x, h - 60 - bh, x + 40, h - 61], fill=(40, 90, 200))
    draw.text((80, 10), "Hisobot 2026", fill=(0, 0, 0), font=_font(28))
    return img


def make_texture(seed: int, size: tuple[int, int] = (800, 600)) -> Image.Image:
    """«Фото»-подобная картинка: зелёно-голубой пейзаж из полос и шума."""
    rnd = random.Random(seed)
    w, h = size
    img = Image.new("RGB", size, (120, 180, 230))
    draw = ImageDraw.Draw(img)
    horizon = h // 2
    draw.rectangle([0, horizon, w, h], fill=(60, 140, 60))
    for _ in range(400):
        x, y = rnd.randint(0, w), rnd.randint(horizon, h)
        g = rnd.randint(90, 180)
        draw.ellipse([x, y, x + 12, y + 8], fill=(30, g, 40))
    draw.ellipse([w - 180, 40, w - 80, 140], fill=(255, 230, 120))
    return img


def crop_frac(img: Image.Image, left: float, top: float, right: float, bottom: float) -> Image.Image:
    w, h = img.size
    return img.crop((int(w * left), int(h * top), int(w * (1 - right)), int(h * (1 - bottom))))


def add_watermark(img: Image.Image, text: str = "@syn_promo") -> Image.Image:
    out = img.convert("RGBA")
    layer = Image.new("RGBA", out.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    w, h = out.size
    draw.text((w - 300, h - 70), text, fill=(255, 255, 255, 170), font=_font(40))
    return Image.alpha_composite(out, layer).convert("RGB")


def recompress(img: Image.Image, quality: int = 40, scale: float = 0.6) -> Image.Image:
    w, h = img.size
    small = img.resize((int(w * scale), int(h * scale)), Image.Resampling.BILINEAR)
    return Image.open(io.BytesIO(to_bytes(small, "JPEG", quality))).convert("RGB")


@pytest.fixture
def png_bytes() -> Callable[[Image.Image], bytes]:
    return to_bytes


@pytest.fixture
def imgtools() -> SimpleNamespace:
    """Функции генерации и искажения картинок (тестовые модули не импортируют conftest)."""
    return SimpleNamespace(
        to_bytes=to_bytes,
        banner=make_banner,
        chart=make_chart,
        texture=make_texture,
        crop=crop_frac,
        watermark=add_watermark,
        recompress=recompress,
    )


@pytest.fixture
def creatives() -> dict[str, Image.Image]:
    """Пять заведомо разных креативов."""
    return {
        "casino": make_banner((20, 20, 60), (255, 215, 0), (200, 30, 60), "KAZINO 777", "Bonus 500% SYN1", 1),
        "news": make_banner((240, 240, 240), (30, 120, 60), (60, 160, 230), "Yangiliklar", "Ob-havo va sport", 2),
        "credit": make_banner((10, 80, 20), (250, 250, 250), (255, 140, 0), "Kredit 0%", "Tez pul onlayn", 3),
        "chart": make_chart(4),
        "landscape": make_texture(5),
    }


@pytest.fixture
def clean_ocr_env(monkeypatch: pytest.MonkeyPatch, tmp_path) -> Iterator[None]:  # type: ignore[no-untyped-def]
    """Изолировать выбор OCR-движка от окружения машины."""
    from kuzatuv.inference import ocr

    monkeypatch.delenv("KUZATUV_OCR_BACKEND", raising=False)
    monkeypatch.delenv("KUZATUV_PADDLE_LANG", raising=False)
    monkeypatch.delenv("KUZATUV_OCR_THREADS", raising=False)
    monkeypatch.delenv("OMP_NUM_THREADS", raising=False)  # import paddle выставляет его в 1
    monkeypatch.setenv("XATTOT_MODEL_DIR", str(tmp_path / "no-xattot"))
    # настоящий PaddleOCR из venv не участвует (тесты, которым он нужен, ставят подменный пакет)
    monkeypatch.setattr(ocr, "_paddle_installed", lambda: False)
    ocr.reset_ocr()
    yield
    ocr.reset_ocr()
