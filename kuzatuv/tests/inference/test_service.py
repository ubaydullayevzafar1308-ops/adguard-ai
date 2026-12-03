"""Публичный интерфейс inference.service, сведения о моделях и граница модуля (7.8-11, 7.8-13)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import kuzatuv
from kuzatuv.inference import service
from kuzatuv.inference._common import LazyModel, load_image

AGREED = ("ocr", "pdq", "clip", "clip_batch", "minhash", "model_info", "jaccard", "image_similarity")


def test_agreed_functions_exist() -> None:
    for name in AGREED:
        assert callable(getattr(service, name)), name


def test_model_info_has_name_and_version_for_every_result(clean_ocr_env) -> None:  # type: ignore[no-untyped-def]
    info = service.model_info()
    assert set(info) == {"ocr", "pdq", "clip", "minhash"}
    for key, mi in info.items():
        assert mi.name and mi.version, key
    assert info["clip"].name == "open_clip/ViT-B-32"
    assert "laion2b_s34b_b79k" in info["clip"].version
    assert info["minhash"].extra["num_perm"] == "128"
    assert info["minhash"].extra["shingle_words"] == "3"


def test_ocr_text_joins_words() -> None:
    words = [
        service.OcrWordResult("Kazino", 0.9, (0, 0, 10, 10)),
        service.OcrWordResult("777", 0.8, (12, 0, 20, 10)),
    ]
    assert service.ocr_text(words) == "Kazino 777"


def test_load_image_errors_are_russian_value_errors() -> None:
    with pytest.raises(ValueError, match="Пустое изображение"):
        load_image(b"")
    with pytest.raises(ValueError, match="Не удалось прочитать изображение"):
        load_image(b"<html>")


def test_load_image_flattens_transparency(imgtools) -> None:  # type: ignore[no-untyped-def]
    from PIL import Image

    rgba = Image.new("RGBA", (10, 10), (255, 0, 0, 0))
    img = load_image(imgtools.to_bytes(rgba))
    assert img.mode == "RGB" and img.getpixel((5, 5)) == (255, 255, 255)


def test_lazy_model_loads_once() -> None:
    calls: list[int] = []
    lazy = LazyModel(lambda: calls.append(1) or "model")
    assert not lazy.loaded
    assert lazy.get() == "model" and lazy.get() == "model"
    assert calls == [1] and lazy.loaded
    lazy.reset()
    assert not lazy.loaded


def test_ml_libraries_are_imported_only_inside_inference() -> None:
    """7.8-13: остальные модули зовут inference только через service/порты."""
    pattern = re.compile(r"^\s*(?:import|from)\s+(pdqhash|open_clip|datasketch|paddleocr|onnxruntime)\b", re.M)
    root = Path(kuzatuv.__file__).parent
    offenders = [
        str(path.relative_to(root))
        for path in root.rglob("*.py")
        if "inference" not in path.relative_to(root).parts[:1] and pattern.search(path.read_text("utf-8"))
    ]
    assert offenders == []


def test_minhash_and_clip_results_carry_model() -> None:
    mh = service.minhash("bir ikki uch")
    assert (mh.model, mh.version) == (service.model_info()["minhash"].name, service.model_info()["minhash"].version)


def test_ocr_reads_same_image_once(monkeypatch) -> None:
    """Три модуля читают картинку поста — движок OCR должен отработать один раз."""
    from kuzatuv.inference import service

    calls: list[bytes] = []

    class Engine:
        def read(self, image: bytes) -> list:
            calls.append(image)
            return []

    engine = Engine()
    monkeypatch.setattr(service._ocr, "get_ocr", lambda: engine)
    for _ in range(3):
        service.ocr(b"one")
    service.ocr(b"two")
    assert calls == [b"one", b"two"]
