"""Реальный OCR на синтетическом баннере (3-17, 7.8-03, M9): слово найдено, рамка совпадает с надписью.

Работает с тем движком, который выбрал inference (Xattot → PaddleOCR). Пропускается, только если ни одного
движка нет (образ/venv без extra ``ocr`` и без моделей Xattot) — в образе с ``WITH_ML=1`` движок есть всегда
(сборка падает, если ``service.available()["ocr"]`` ложно).
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from PIL import Image

pytestmark = pytest.mark.ml

ROOT = Path(__file__).resolve().parents[2]
BANNER = ROOT / "data" / "synthetic" / "out" / "images" / "banner_ocr_kazino.jpg"


@pytest.fixture(scope="module")
def ocr_words():  # type: ignore[no-untyped-def]
    from kuzatuv.inference import service

    if not BANNER.is_file():
        pytest.skip("нет data/synthetic/out/images/banner_ocr_kazino.jpg")
    service.reset_models()
    if not service.available()["ocr"]:
        pytest.skip(f"OCR-движок не установлен: {service.model_info()['ocr'].extra.get('reason', '')}")
    return service.ocr(BANNER.read_bytes())


def _red_text_box(path: Path) -> tuple[int, int, int, int]:
    """Рамка надписи KAZINO по пикселям: генератор рисует её цветом (200, 0, 30)."""
    arr = np.asarray(Image.open(path).convert("RGB"), dtype=np.int16)
    mask = (arr[:, :, 0] > 140) & (arr[:, :, 1] < 70) & (arr[:, :, 2] < 90)
    ys, xs = np.nonzero(mask)
    assert len(xs) > 500, "на баннере не найдена красная надпись"
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def _iou(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> float:
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union else 0.0


def test_banner_text_recognized(ocr_words) -> None:  # type: ignore[no-untyped-def]
    texts = [w.text.lower() for w in ocr_words]
    assert "kazino" in texts, texts
    assert any("bonus" in t for t in texts), texts


def test_words_carry_confidence_bbox_and_model(ocr_words) -> None:  # type: ignore[no-untyped-def]
    w, h = Image.open(BANNER).size
    for word in ocr_words:
        assert 0.0 <= word.confidence <= 1.0
        x0, y0, x1, y1 = word.bbox
        assert 0 <= x0 < x1 <= w and 0 <= y0 < y1 <= h, word
        assert word.model and word.version
    kazino = next(x for x in ocr_words if x.text.lower() == "kazino")
    assert kazino.confidence >= 0.8


def test_kazino_bbox_matches_text_on_banner(ocr_words) -> None:  # type: ignore[no-untyped-def]
    """M9 «слово на баннере подсвечено рамкой»: рамка слова совпадает с надписью (IoU ≥ 0.5)."""
    kazino = next(x for x in ocr_words if x.text.lower() == "kazino")
    truth = _red_text_box(BANNER)
    assert _iou(tuple(kazino.bbox), truth) >= 0.5, (kazino.bbox, truth)
