"""Реальные PDQ (pdqhash) и CLIP (open_clip ViT-B-32, laion2b_s34b_b79k, CPU) — маркер ml.

Приёмка 7.2: «оригинал / обрезка / водяной знак / пережатие» ≥ 88, разные картинки < 72 — на картинках,
сгенерированных Pillow. Пропускаются, если extra ml не установлен или веса CLIP не скачаны.
"""

from __future__ import annotations

import itertools
import math
import os
import sys
from pathlib import Path

import pytest

from kuzatuv.core.ports import Hasher, ImageEmbedder, PdqHash
from kuzatuv.inference import clip as clip_mod
from kuzatuv.inference import service

pytestmark = pytest.mark.ml

pytest.importorskip("pdqhash")


@pytest.fixture(scope="module")
def embedder():  # type: ignore[no-untyped-def]
    # тесты без сети: веса берутся только из локального кэша (скачать: python -m kuzatuv.inference.download_weights)
    os.environ["HF_HUB_OFFLINE"] = "1"
    if "huggingface_hub" in sys.modules:
        sys.modules["huggingface_hub"].constants.HF_HUB_OFFLINE = True
    pytest.importorskip("torch")
    pytest.importorskip("open_clip")
    emb = clip_mod.get_embedder()
    try:
        emb.load()
    except Exception as exc:  # нет весов и нет сети
        pytest.skip(f"веса CLIP недоступны: {exc}")
    return emb


# ---------------------------------------------------------------- PDQ


def test_pdq_bits_and_quality(creatives, png_bytes) -> None:  # type: ignore[no-untyped-def]
    result = service.pdq(png_bytes(creatives["casino"]))
    bits, quality = result
    assert len(bits) == 256 and set(bits) <= {"0", "1"}
    assert 0 <= quality <= 100 and quality >= 50  # насыщенная картинка — высокое качество
    assert result.model == "pdqhash" and result.version not in ("", "не установлен")
    assert service.pdq(png_bytes(creatives["casino"])) == result  # детерминизм


def test_pdq_accepts_jpeg_and_rgba(creatives, imgtools) -> None:  # type: ignore[no-untyped-def]
    img = creatives["news"]
    png_rgba = imgtools.to_bytes(img.convert("RGBA"))
    jpeg = imgtools.to_bytes(img, "JPEG", 95)
    assert service.hamming(service.pdq(png_rgba), service.pdq(jpeg)) <= 16


def test_pdq_variants(creatives, png_bytes) -> None:  # type: ignore[no-untyped-def]
    data = png_bytes(creatives["credit"])
    variants = service.pdq_variants(data)
    assert len(variants) == 19
    assert variants[0] == service.pdq(data)
    assert all(len(v.bits) == 256 for v in variants)


def test_hasher_port(creatives, png_bytes) -> None:  # type: ignore[no-untyped-def]
    hasher = service.get_hasher()
    assert isinstance(hasher, Hasher)
    h = hasher.pdq(png_bytes(creatives["chart"]))
    assert isinstance(h, PdqHash) and len(h.bits) == 256


def test_pdq_rejects_garbage() -> None:
    with pytest.raises(ValueError):
        service.pdq(b"\x89PNG not really")


# ---------------------------------------------------------------- CLIP


def test_clip_vector_512_l2_normalized(embedder, creatives, png_bytes) -> None:  # type: ignore[no-untyped-def]
    vec = service.clip(png_bytes(creatives["casino"]))
    assert len(vec) == 512
    assert math.sqrt(sum(v * v for v in vec)) == pytest.approx(1.0, abs=1e-4)
    assert vec.model == "open_clip/ViT-B-32"
    assert "laion2b_s34b_b79k" in vec.version


def test_clip_config_from_tz() -> None:
    assert clip_mod.CLIP_ARCH == "ViT-B-32"
    assert clip_mod.CLIP_PRETRAINED == "laion2b_s34b_b79k"
    assert clip_mod.CLIP_DEVICE == "cpu"
    assert clip_mod.CLIP_BATCH_SIZE == 16


def test_clip_model_runs_on_cpu(embedder) -> None:  # type: ignore[no-untyped-def]
    assert {p.device.type for p in embedder._model.parameters()} == {"cpu"}


def test_clip_batch_in_chunks_of_16_preserves_order(embedder, creatives, png_bytes, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    images = [png_bytes(img) for img in creatives.values()]
    batch_input = (images * 4)[:20]  # 20 картинок → проходы по 16 и 4
    sizes: list[int] = []
    original = embedder._model.encode_image

    def spy(x):  # type: ignore[no-untyped-def]
        sizes.append(x.shape[0])
        return original(x)

    monkeypatch.setattr(embedder._model, "encode_image", spy)
    vectors = service.clip_batch(batch_input)
    assert sizes == [16, 4]
    assert len(vectors) == 20
    singles = [service.clip(img) for img in images]
    for i, vec in enumerate(vectors):
        assert service.cosine(vec, singles[i % len(images)]) == pytest.approx(1.0, abs=1e-4)
    assert service.clip_batch([]) == []


def test_embedder_port(embedder, creatives, png_bytes) -> None:  # type: ignore[no-untyped-def]
    port = service.get_embedder()
    assert isinstance(port, ImageEmbedder)
    assert len(port.embed(png_bytes(creatives["news"]))) == 512


# ---------------------------------------------------------------- приёмка 7.2


def _signature(img, png_bytes):  # type: ignore[no-untyped-def]
    data = png_bytes(img)
    return service.pdq_variants(data), service.clip(data)


def _sim(a, b) -> float:  # type: ignore[no-untyped-def]
    return service.image_similarity(a[0], b[0], a[1], b[1])


def test_same_creative_variants_are_at_least_88(embedder, creatives, imgtools, png_bytes) -> None:  # type: ignore[no-untyped-def]
    report: dict[str, float] = {}
    for name in ("casino", "news", "credit"):
        original = creatives[name]
        base = _signature(original, png_bytes)
        variants = {
            "обрезка 5% по краям": imgtools.crop(original, 0.05, 0.05, 0.05, 0.05),
            "обрезка 10% снизу": imgtools.crop(original, 0, 0, 0, 0.10),
            "обрезка 8% справа": imgtools.crop(original, 0, 0, 0.08, 0),
            "водяной знак": imgtools.watermark(original),
            "пережатие JPEG q40 + 60%": imgtools.recompress(original),
        }
        for label, variant in variants.items():
            report[f"{name}: {label}"] = _sim(base, _signature(variant, png_bytes))
    failed = {k: v for k, v in report.items() if v < service.IMAGE_SAME_THRESHOLD}
    assert not failed, f"ниже 88: {failed}; все: {report}"
    assert all(service.classify_image_similarity(v) == "same" for v in report.values())


def test_watermark_and_recompress_pass_even_with_single_pdq(embedder, creatives, imgtools, png_bytes) -> None:  # type: ignore[no-untyped-def]
    original = creatives["casino"]
    o = png_bytes(original)
    for variant in (imgtools.watermark(original), imgtools.recompress(original)):
        v = png_bytes(variant)
        sim = service.image_similarity(service.pdq(o), service.pdq(v), service.clip(o), service.clip(v))
        assert sim >= 88


def test_different_images_are_below_72(embedder, creatives, png_bytes) -> None:  # type: ignore[no-untyped-def]
    sigs = {name: _signature(img, png_bytes) for name, img in creatives.items()}
    report = {f"{a}/{b}": _sim(sigs[a], sigs[b]) for a, b in itertools.combinations(sigs, 2)}
    failed = {k: v for k, v in report.items() if v >= service.IMAGE_PROBABLE_THRESHOLD}
    assert not failed, f"не ниже 72: {failed}; все: {report}"


# ---------------------------------------------------------------- синтетика data/synthetic (если сгенерирована)

SYNTHETIC_IMAGES = Path(__file__).resolve().parents[2] / "data" / "synthetic" / "out" / "images"


def _synthetic(name: str) -> bytes:
    path = SYNTHETIC_IMAGES / f"{name}.jpg"
    if not path.is_file():
        pytest.skip(f"нет синтетики {path} (make_synthetic.py ещё не запускался)")
    return path.read_bytes()


def _sig_bytes(data: bytes):  # type: ignore[no-untyped-def]
    return service.pdq_variants(data), service.clip(data)


@pytest.mark.parametrize("creative", ["a", "b", "c"])
def test_synthetic_campaign_variants_at_least_88(embedder, creative) -> None:  # type: ignore[no-untyped-def]
    base = _sig_bytes(_synthetic(f"creative_{creative}_original"))
    for kind in ("crop", "watermark", "recompress", "bg"):
        sim = _sim(base, _sig_bytes(_synthetic(f"creative_{creative}_{kind}")))
        assert sim >= 88, f"creative_{creative}_original / {kind}: {sim}"


def test_synthetic_different_creatives_below_72(embedder) -> None:  # type: ignore[no-untyped-def]
    names = ["creative_a_original", "creative_b_original", "creative_c_original", "noise_books", "noise_city"]
    sigs = {n: _sig_bytes(_synthetic(n)) for n in names}
    for a, b in itertools.combinations(names, 2):
        assert _sim(sigs[a], sigs[b]) < 72, f"{a}/{b}"


# ---------------------------------------------------------------- реальный OCR-движок (если установлен)


def test_real_ocr_engine_reads_banner(imgtools) -> None:  # type: ignore[no-untyped-def]
    from kuzatuv.inference import ocr as ocr_mod

    ocr_mod.reset_ocr()
    if not service.available()["ocr"]:
        pytest.skip(f"OCR-движок не установлен: {service.model_info()['ocr'].extra.get('reason', '')}")
    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("RGB", (640, 160), (255, 255, 255))
    ImageDraw.Draw(img).text((20, 40), "KAZINO BONUS", fill=(0, 0, 0), font=ImageFont.load_default(size=64))
    words = service.ocr(imgtools.to_bytes(img))
    texts = " ".join(w.text for w in words).lower()
    assert "kazino" in texts
    assert all(w.model and w.version for w in words)
