"""Реальный OCR на синтетическом баннере: рамки слов в пикселях исходной картинки (ТЗ 7.8, M9; 7.8-18).

Истина берётся из пикселей баннера (``data/synthetic/make_synthetic.py::banner_ocr``): KAZINO нарисован цветом
(200, 0, 30), строка «BONUS 200%» — (255, 215, 80) ниже белой плашки (y > 340; выше — жёлтые кружки).
Тест работает без переменных окружения (умолчание языка PaddleOCR — ``ru``, 7.8-19) и пропускается, только
если ни одного OCR-движка нет.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from PIL import Image

pytestmark = pytest.mark.ml

ROOT = Path(__file__).resolve().parents[2]
BANNER = ROOT / "data" / "synthetic" / "out" / "images" / "banner_ocr_kazino.jpg"

Box = tuple[int, int, int, int]


@pytest.fixture(scope="module")
def ocr_words():  # type: ignore[no-untyped-def]
    from kuzatuv.inference import ocr, service

    if not BANNER.is_file():
        pytest.skip("нет data/synthetic/out/images/banner_ocr_kazino.jpg")
    mp = pytest.MonkeyPatch()
    mp.delenv("KUZATUV_PADDLE_LANG", raising=False)  # проверяем именно умолчание
    mp.delenv("KUZATUV_OCR_BACKEND", raising=False)
    ocr.reset_ocr()
    try:
        if not service.available()["ocr"]:
            pytest.skip(f"OCR-движок не установлен: {service.model_info()['ocr'].extra.get('reason', '')}")
        yield service.ocr(BANNER.read_bytes())
    finally:
        mp.undo()
        ocr.reset_ocr()


def _box(mask: np.ndarray) -> Box:
    ys, xs = np.nonzero(mask)
    assert len(xs) > 300, "на баннере не найдена надпись"
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def _rgb() -> np.ndarray:
    return np.asarray(Image.open(BANNER).convert("RGB"), dtype=np.int16)


def _kazino_truth() -> Box:
    arr = _rgb()
    return _box((arr[:, :, 0] > 140) & (arr[:, :, 1] < 70) & (arr[:, :, 2] < 90))


def _bonus_line_truth() -> tuple[Box, Box]:
    """Рамки «BONUS» и «200%» по жёлтым пикселям; слова разделены самым широким промежутком по x."""
    arr = _rgb()
    mask = (arr[:, :, 0] > 190) & (arr[:, :, 1] > 150) & (arr[:, :, 2] < 150)
    mask[:340] = False
    cols = np.nonzero(mask.any(axis=0))[0]
    gap = int(np.argmax(np.diff(cols)))
    split = int(cols[gap]) + 1
    left, right = mask.copy(), mask.copy()
    left[:, split:] = False
    right[:, :split] = False
    return _box(left), _box(right)


def _iou(a: Box, b: Box) -> float:
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union else 0.0


def _union(boxes: list[Box]) -> Box:
    return min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)


def test_banner_words_recognized(ocr_words) -> None:  # type: ignore[no-untyped-def]
    texts = [w.text.lower() for w in ocr_words]
    assert "kazino" in texts, texts
    assert any("bonus" in t for t in texts), texts
    assert any("200" in t for t in texts), texts


def test_kazino_bbox_in_source_pixels(ocr_words) -> None:  # type: ignore[no-untyped-def]
    kazino = next(w for w in ocr_words if w.text.lower() == "kazino")
    truth = _kazino_truth()
    assert _iou(tuple(kazino.bbox), truth) >= 0.5, (kazino.bbox, truth)


def test_bonus_line_bbox_in_source_pixels(ocr_words) -> None:  # type: ignore[no-untyped-def]
    """С UVDoc рамка «BONUS» уезжала к нижнему краю (IoU ≈ 0,14) — теперь совпадает с надписью."""
    bonus_truth, pct_truth = _bonus_line_truth()
    bonus = [tuple(w.bbox) for w in ocr_words if "bonus" in w.text.lower()]
    pct = [tuple(w.bbox) for w in ocr_words if "200" in w.text]
    assert bonus and pct, [w.text for w in ocr_words]
    line_truth = _union([bonus_truth, pct_truth])
    assert _iou(_union(bonus + pct), line_truth) >= 0.5, (bonus, pct, line_truth)
    if bonus == pct:  # движок не разделил строку на слова — проверяем строку целиком
        return
    assert _iou(bonus[0], bonus_truth) >= 0.5, (bonus[0], bonus_truth)
    assert _iou(pct[0], pct_truth) >= 0.5, (pct[0], pct_truth)
