"""Приёмка 7.2 на синтетике: оригинал / обрезка / водяной знак / другой фон / пережатие >= 88, разные < 72.

Формула ТЗ: sim = 0.35 × (1 − hamming(PDQ)/256) + 0.65 × cosine(CLIP ViT-B-32 laion2b_s34b_b79k), в процентах.
Тяжёлый тест (маркер ml): нужны pdqhash, torch, open_clip и веса модели в кэше.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.ml


@pytest.fixture(scope="module")
def features(generated: dict[str, Path], manifest: dict[str, Any]):
    np = pytest.importorskip("numpy")
    pdqhash = pytest.importorskip("pdqhash")
    torch = pytest.importorskip("torch")
    open_clip = pytest.importorskip("open_clip")
    from PIL import Image

    try:
        model, _, preprocess = open_clip.create_model_and_transforms("ViT-B-32", pretrained="laion2b_s34b_b79k")
    except Exception as exc:  # noqa: BLE001 — нет весов и сети
        pytest.skip(f"веса CLIP недоступны: {exc}")
    model.eval()
    out: dict[str, Any] = {}
    for name in manifest["images"]:
        img = Image.open(generated["out"] / "images" / name).convert("RGB")
        bits, quality = pdqhash.compute(np.asarray(img))
        with torch.no_grad():
            emb = model.encode_image(preprocess(img).unsqueeze(0))[0]
        out[name] = (bits, quality, emb / emb.norm())
    return out


def _sim(a, b) -> float:
    ham = int((a[0] != b[0]).sum())
    cos = float(a[2] @ b[2])
    return 100 * (0.35 * (1 - ham / 256) + 0.65 * cos)


def test_same_campaign_pairs_ge_88(features, manifest: dict[str, Any]) -> None:
    for a, b in manifest["creative_pairs"]["same"]:
        assert _sim(features[a], features[b]) >= 88, (a, b)


def test_different_pairs_lt_72(features, manifest: dict[str, Any]) -> None:
    for a, b in manifest["creative_pairs"]["different"]:
        assert _sim(features[a], features[b]) < 72, (a, b)


def test_pdq_quality(features) -> None:
    assert all(q >= 50 for _, q, _ in features.values())
