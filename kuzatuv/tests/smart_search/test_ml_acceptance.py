"""Приёмка 7.2 с настоящими моделями (маркер ml): PDQ (pdqhash) + CLIP ViT-B-32 laion2b_s34b_b79k, CPU.

* синтетика (``data/synthetic/out``, ``manifest.creative_pairs``): «оригинал / обрезка / с водяным знаком /
  пережатие / другой фон» ≥ 88, разные картинки < 72 — через тот же путь, что у обработчика
  (``service._compute_images_sync`` → ``similarity.image_similarity`` со списками PDQ-вариантов);
* картинки Pillow, сгенерированные в тесте: те же преобразования;
* сквозной прогон на БД: синтетика → collector → outbox → smart_search с реальными моделями → группы сетей.

Пропускаются, если extra ml не установлен или веса CLIP не скачаны (сеть в тестах не используется).
"""

from __future__ import annotations

import io
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

from kuzatuv.core.blob import sha256_hex
from kuzatuv.core.events import HandlerRegistry
from kuzatuv.smart_search import service
from kuzatuv.smart_search import similarity as sim

pytestmark = pytest.mark.ml

ROOT = Path(__file__).resolve().parents[2]
SYN = ROOT / "data" / "synthetic" / "out"
MANIFEST = SYN / "manifest.json"


@pytest.fixture(scope="module")
def real_models():  # type: ignore[no-untyped-def]
    os.environ["HF_HUB_OFFLINE"] = "1"
    if "huggingface_hub" in sys.modules:
        sys.modules["huggingface_hub"].constants.HF_HUB_OFFLINE = True
    pytest.importorskip("pdqhash")
    pytest.importorskip("torch")
    pytest.importorskip("open_clip")
    from kuzatuv.inference import clip as clip_mod

    emb = clip_mod.get_embedder()
    try:
        emb.load()
    except Exception as exc:  # нет весов и нет сети
        pytest.skip(f"веса CLIP недоступны: {exc}")
    return emb


def _features(images: dict[str, bytes]) -> dict[str, service._Image]:
    by_sha = {sha256_hex(data): name for name, data in images.items()}
    computed, failed = service._compute_images_sync([(sha256_hex(d), d) for d in images.values()], with_ocr=False)
    assert not failed
    return {by_sha[sha]: feats for sha, feats in computed.items()}


def _pair_similarity(feats: dict[str, service._Image], a: str, b: str) -> float:
    fa, fb = feats[a], feats[b]
    return sim.image_similarity(fa.pdq_all, fb.pdq_all, fa.clip, fb.clip)


def _manifest() -> dict:
    if not MANIFEST.exists():
        pytest.skip("нет data/synthetic/out (make_synthetic.py)")
    return json.loads(MANIFEST.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def synthetic_features(real_models):  # type: ignore[no-untyped-def]
    manifest = _manifest()
    names = {n for pair in manifest["creative_pairs"]["same"] + manifest["creative_pairs"]["different"] for n in pair}
    return _features({n: (SYN / "images" / n).read_bytes() for n in sorted(names)})


def _same_pairs() -> list[tuple[str, str]]:
    return [tuple(p) for p in _manifest_or_empty()["creative_pairs"]["same"]]


def _different_pairs() -> list[tuple[str, str]]:
    return [tuple(p) for p in _manifest_or_empty()["creative_pairs"]["different"]]


def _manifest_or_empty() -> dict:
    if not MANIFEST.exists():
        return {"creative_pairs": {"same": [], "different": []}}
    return json.loads(MANIFEST.read_text(encoding="utf-8"))


def _pair_id(pair: tuple[str, str]) -> str:
    return f"{Path(pair[0]).stem}-vs-{Path(pair[1]).stem}"


@pytest.mark.parametrize("pair", _same_pairs(), ids=_pair_id)
def test_synthetic_same_campaign_at_least_88(synthetic_features, pair) -> None:  # type: ignore[no-untyped-def]
    """Оригинал / обрезка (crop) / водяной знак (watermark) / пережатие (recompress) / другой фон (bg) ≥ 88."""
    value = _pair_similarity(synthetic_features, *pair)
    assert value >= sim.IMAGE_SAME_THRESHOLD, f"{pair}: {value:.2f}"
    assert sim.image_level(value) == "same"


@pytest.mark.parametrize("pair", _different_pairs(), ids=_pair_id)
def test_synthetic_different_images_below_72(synthetic_features, pair) -> None:  # type: ignore[no-untyped-def]
    value = _pair_similarity(synthetic_features, *pair)
    assert value < sim.IMAGE_PROBABLE_THRESHOLD, f"{pair}: {value:.2f}"
    assert sim.image_level(value) == "different"


def test_synthetic_pairs_cover_all_transformations() -> None:
    manifest = _manifest()
    variants = {manifest["images"][b]["variant"] for _a, b in manifest["creative_pairs"]["same"]}
    assert {"crop", "watermark", "recompress"} <= variants


# --------------------------------------------------------------------------- картинки Pillow


def _banner(seed: int):  # type: ignore[no-untyped-def]
    import random

    from PIL import Image, ImageDraw

    rnd = random.Random(seed)
    w, h = 640, 400
    img = Image.new("RGB", (w, h))
    draw = ImageDraw.Draw(img)
    c1 = tuple(rnd.randrange(256) for _ in range(3))
    c2 = tuple(rnd.randrange(256) for _ in range(3))
    for y in range(h):
        t = y / h
        draw.line([(0, y), (w, y)], fill=tuple(int(a * (1 - t) + b * t) for a, b in zip(c1, c2, strict=True)))
    for _ in range(6):
        x0, y0 = rnd.randrange(w - 150), rnd.randrange(h - 150)
        box = [x0, y0, x0 + rnd.randrange(60, 150), y0 + rnd.randrange(60, 150)]
        color = tuple(rnd.randrange(256) for _ in range(3))
        (draw.ellipse if rnd.random() < 0.5 else draw.rectangle)(box, fill=color)
    draw.text((40, 40), f"PROMO {seed} BONUS", fill=(255, 255, 255))
    return img


def _document(seed: int):  # type: ignore[no-untyped-def]
    """Совсем другая картинка: светлый «документ» с полосами текста и таблицей (не баннер)."""
    import random

    from PIL import Image, ImageDraw

    rnd = random.Random(seed)
    img = Image.new("RGB", (640, 400), (248, 248, 240))
    draw = ImageDraw.Draw(img)
    for row in range(14):
        y = 20 + row * 26
        draw.rectangle([30, y, 30 + rnd.randrange(250, 580), y + 10], fill=(60, 60, 70))
    for x in range(30, 620, 118):
        draw.line([(x, 300), (x, 390)], fill=(20, 20, 120), width=2)
    return img


def _to_bytes(img, fmt: str = "PNG", quality: int = 95) -> bytes:  # type: ignore[no-untyped-def]
    buf = io.BytesIO()
    img.save(buf, format=fmt, quality=quality) if fmt == "JPEG" else img.save(buf, format=fmt)
    return buf.getvalue()


def _variants(seed: int) -> dict[str, bytes]:
    from PIL import ImageDraw

    original = _banner(seed)
    w, h = original.size
    crop = original.crop((int(w * 0.04), int(h * 0.04), int(w * 0.96), int(h * 0.96)))
    watermark = original.copy()
    draw = ImageDraw.Draw(watermark)
    draw.rectangle([w - 200, h - 60, w - 10, h - 10], fill=(255, 255, 255))
    draw.text((w - 190, h - 45), "@some_channel", fill=(0, 0, 0))
    recompress = original.resize((int(w * 0.6), int(h * 0.6)))
    return {
        "original": _to_bytes(original),
        "crop": _to_bytes(crop),
        "watermark": _to_bytes(watermark),
        "recompress": _to_bytes(recompress, "JPEG", 40),
        "different": _to_bytes(_document(seed)),
    }


@pytest.fixture(scope="module")
def pillow_features(real_models):  # type: ignore[no-untyped-def]
    return _features(_variants(7))


@pytest.mark.parametrize("variant", ["crop", "watermark", "recompress"])
def test_pillow_variant_at_least_88(pillow_features, variant) -> None:  # type: ignore[no-untyped-def]
    value = _pair_similarity(pillow_features, "original", variant)
    assert value >= sim.IMAGE_SAME_THRESHOLD, f"{variant}: {value:.2f}"


def test_pillow_different_below_72(pillow_features) -> None:  # type: ignore[no-untyped-def]
    value = _pair_similarity(pillow_features, "original", "different")
    assert value < sim.IMAGE_PROBABLE_THRESHOLD, f"{value:.2f}"


def test_real_model_names_recorded(pillow_features) -> None:  # type: ignore[no-untyped-def]
    models = pillow_features["original"].models
    assert models["pdq"].startswith("pdqhash")
    assert "ViT-B-32" in models["clip"] and "laion2b_s34b_b79k" in models["clip"]


# --------------------------------------------------------------------------- сквозной прогон на БД


async def test_synthetic_pipeline_real_models(sessionmaker, run_outbox, blob_store, real_models) -> None:  # type: ignore[no-untyped-def]
    """Синтетика → collector → post.captured.v1 → smart_search (реальные PDQ/CLIP) → группы кампаний сетей."""
    from kuzatuv.collector import service as collector
    from kuzatuv.smart_search import handlers

    manifest = _manifest()
    fetched = datetime.fromisoformat(manifest["base_time"]).astimezone(UTC)
    async with sessionmaker() as s, s.begin():
        for ch in manifest["channels"]:
            await collector.ingest_page_html(s, ch["username"], (SYN / ch["page"]).read_text(encoding="utf-8"), fetched)
    reg = HandlerRegistry()
    handlers.register(reg)
    result = await run_outbox(registry=reg)
    assert result.failed == 0

    network_of = {c["username"]: c["network"] for c in manifest["channels"]}
    async with sessionmaker() as s:
        groups = await service.list_creative_groups(s)
        all_ids = [p for g in groups for p in g.post_ids]
        posts = {p.id: p for p in await collector.get_posts(s, all_ids)}
        seen: dict[str, set[str]] = {}
        for g in groups:
            nets = {network_of[posts[p].username] for p in g.post_ids}
            assert len(nets) == 1 and None not in nets, f"группа {g.id}: {nets}"
            seen.setdefault(nets.pop(), set()).update(posts[p].username for p in g.post_ids)
        assert set(seen) == {n["code"] for n in manifest["networks"]}
        assert all(len(chs) >= 2 for chs in seen.values())
