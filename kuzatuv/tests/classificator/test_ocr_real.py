"""M9 с настоящим OCR: слово «KAZINO» на синтетическом баннере даёт признак forbidden_topic с рамкой (bbox).

Через ``classificator.service.recompute`` и реальный ``kuzatuv.inference.service.ocr`` (PaddleOCR/Xattot).
Пропускается, если OCR-движка нет.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

import kuzatuv.inference.service as real_inference
from kuzatuv.classificator import service

pytestmark = pytest.mark.ml

ROOT = Path(__file__).resolve().parents[2]
BANNER = ROOT / "data" / "synthetic" / "out" / "images" / "banner_ocr_kazino.jpg"


def _kazino_truth() -> tuple[int, int, int, int]:
    arr = np.asarray(Image.open(BANNER).convert("RGB"), dtype=np.int16)
    ys, xs = np.nonzero((arr[:, :, 0] > 140) & (arr[:, :, 1] < 70) & (arr[:, :, 2] < 90))
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def _iou(a: list[int] | tuple[int, ...], b: tuple[int, ...]) -> float:
    x0, y0, x1, y1 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    inter = max(0, x1 - x0) * max(0, y1 - y0)
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union else 0.0


async def test_banner_word_highlighted_with_bbox(db_session, rule_set, make_post, blob_store, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    if not BANNER.is_file():
        pytest.skip("нет data/synthetic/out/images/banner_ocr_kazino.jpg")
    monkeypatch.setitem(sys.modules, "kuzatuv.inference.service", real_inference)
    if not real_inference.available()["ocr"]:
        pytest.skip("OCR-движок не установлен")

    sha = await blob_store.put(BANNER.read_bytes(), "image/jpeg")
    make_post(1, "Omadingizni sinab ko'ring! 👉 @syn_luckyspin_bot", media=[sha])
    sig = await service.recompute(db_session, 1)
    f = sig.feature("forbidden_topic")
    assert f is not None, sig.features
    assert f.source == "ocr" and f.media_sha256 == sha and f.bbox is not None
    assert _iou(f.bbox, _kazino_truth()) >= 0.5
    assert sig.context["ocr"][0]["model"]
