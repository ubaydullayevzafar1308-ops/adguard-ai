"""Публичный вход модуля inference (7.8) — единственное, что импортируют соседи.

Функции синхронные и без session (CPU-инференс в процессе pipeline; интерфейс как у будущего сервиса).
Из асинхронного кода тяжёлые вызовы (``clip``, ``clip_batch``, ``ocr``, ``pdq_variants``) лучше выполнять в
потоке: ``await asyncio.to_thread(inference.service.clip, data)``.

Каждый результат несёт имя и версию модели (атрибуты ``model``/``version``), сводка — ``model_info()``.
Модели загружаются лениво один раз на процесс.

| Функция | Результат |
|---|---|
| ``ocr(image_bytes)`` | ``list[OcrWordResult]`` (``OcrWord``: ``text``/``word``, ``confidence``, ``bbox``) |
| ``pdq(image_bytes)`` | ``PdqResult`` = ``(bits: str[256], quality: int)`` |
| ``pdq_variants(image_bytes)`` | ``list[PdqResult]`` — PDQ полной картинки + обрезанных вариантов |
| ``clip(image_bytes)`` | ``Embedding`` = ``list[float]`` длины 512, L2-норма 1 |
| ``clip_batch(list)`` | ``list[Embedding]``, батчи по 16 |
| ``minhash(text)`` | ``MinHashBytes`` (512 байт) |
| ``jaccard(a, b)`` | ``float`` 0..1 |
| ``image_similarity(pdq_a, pdq_b, clip_a, clip_b)`` | ``float`` 0..100 |
"""

from __future__ import annotations

import hashlib
import threading
from collections import OrderedDict
from collections.abc import Sequence
from typing import cast

from PIL import Image

from kuzatuv.core.ports import OCR, Hasher, ImageEmbedder, OcrWord  # OcrWord — реэкспорт (OcrWordResult — наследник)

from . import clip as _clip
from . import hashing as _hashing
from . import ocr as _ocr
from .schemas import Embedding as Embedding
from .schemas import MinHashBytes as MinHashBytes
from .schemas import ModelInfo as ModelInfo
from .schemas import OcrWordResult as OcrWordResult
from .schemas import PdqResult as PdqResult
from .similarity import CLIP_WEIGHT as CLIP_WEIGHT
from .similarity import IMAGE_PROBABLE_THRESHOLD as IMAGE_PROBABLE_THRESHOLD
from .similarity import IMAGE_SAME_THRESHOLD as IMAGE_SAME_THRESHOLD
from .similarity import PDQ_WEIGHT as PDQ_WEIGHT
from .similarity import TEXT_SAME_THRESHOLD as TEXT_SAME_THRESHOLD
from .similarity import classify_image_similarity as classify_image_similarity
from .similarity import cosine as cosine
from .similarity import hamming as hamming
from .similarity import image_similarity as image_similarity
from .similarity import is_same_text as is_same_text

__all__ = [
    "CLIP_WEIGHT",
    "IMAGE_PROBABLE_THRESHOLD",
    "IMAGE_SAME_THRESHOLD",
    "PDQ_WEIGHT",
    "TEXT_SAME_THRESHOLD",
    "Embedding",
    "MinHashBytes",
    "ModelInfo",
    "OcrWord",
    "OcrWordResult",
    "PdqResult",
    "available",
    "classify_image_similarity",
    "clip",
    "clip_batch",
    "cosine",
    "get_embedder",
    "get_hasher",
    "get_ocr",
    "hamming",
    "image_similarity",
    "is_same_text",
    "jaccard",
    "minhash",
    "minhash_to_datasketch",
    "model_info",
    "ocr",
    "ocr_text",
    "pdq",
    "pdq_variants",
    "reset_models",
    "shingles",
]

ImageInput = bytes | Image.Image

#: сколько последних картинок помнить (слова с рамками, не сами картинки)
OCR_CACHE_SIZE = 512
_OCR_CACHE: OrderedDict[tuple[int, bytes], tuple[OcrWordResult, ...]] = OrderedDict()
_OCR_CACHE_LOCK = threading.Lock()


# ---------------------------------------------------------------- OCR


def ocr(image_bytes: ImageInput) -> list[OcrWordResult]:
    """Слова на картинке с уверенностью и рамкой. Xattot → PaddleOCR → ``[]`` + WARNING (нет движков).

    Одну картинку поста читают три модуля (smart_search, graph, classificator), а распознавание занимает секунды,
    поэтому итог для тех же байтов берётся из кэша процесса.
    """
    if not isinstance(image_bytes, bytes):
        return list(_ocr.get_ocr().read(image_bytes))
    engine = _ocr.get_ocr()
    key = (id(engine), hashlib.sha256(image_bytes).digest())
    with _OCR_CACHE_LOCK:
        hit = _OCR_CACHE.get(key)
        if hit is not None:
            _OCR_CACHE.move_to_end(key)
            return list(hit)
    words = tuple(engine.read(image_bytes))
    with _OCR_CACHE_LOCK:
        _OCR_CACHE[key] = words
        while len(_OCR_CACHE) > OCR_CACHE_SIZE:
            _OCR_CACHE.popitem(last=False)
    return list(words)


def ocr_text(words: Sequence[OcrWord]) -> str:
    """Склеить слова OCR в строку (для MinHash/признаков по тексту на картинке)."""
    return " ".join(w.text for w in words if w.text)


def get_ocr() -> OCR:
    """Движок OCR процесса как порт ``core.ports.OCR``."""
    return cast(OCR, _ocr.get_ocr())


# ---------------------------------------------------------------- картинки


def pdq(image_bytes: ImageInput) -> PdqResult:
    """PDQ: ``(bits, quality)`` — 256 символов '0'/'1' (для ``bit(256)``) и качество 0..100."""
    return _hashing.pdq(image_bytes)


def pdq_variants(image_bytes: ImageInput) -> list[PdqResult]:
    """PDQ полной картинки (элемент 0 == ``pdq()``) + 18 обрезанных вариантов — для устойчивого к обрезке
    сравнения в ``image_similarity`` (передайте списки вариантов вместо одиночных хешей)."""
    return _hashing.pdq_variants(image_bytes)


def clip(image_bytes: ImageInput) -> Embedding:
    """CLIP ViT-B-32 (laion2b_s34b_b79k, CPU): L2-нормированный вектор из 512 чисел."""
    return _clip.get_embedder().embed_batch([image_bytes])[0]


def clip_batch(images: Sequence[ImageInput]) -> list[Embedding]:
    """CLIP для списка картинок, батчами по 16; порядок результатов совпадает с порядком входа."""
    return _clip.get_embedder().embed_batch(list(images))


def get_embedder() -> ImageEmbedder:
    """Эмбеддер процесса как порт ``core.ports.ImageEmbedder``."""
    return _clip.get_embedder()


# ---------------------------------------------------------------- текст


def minhash(text: str) -> MinHashBytes:
    """MinHash текста: 128 перестановок, шинглы по 3 слова → 512 байт (для ``bytea``)."""
    return _hashing.minhash(text)


def jaccard(a: bytes, b: bytes) -> float:
    """Оценка сходства Жаккара 0..1 по двум MinHash (≥ 0.8 — та же формулировка)."""
    return _hashing.jaccard(a, b)


shingles = _hashing.shingles
minhash_to_datasketch = _hashing.minhash_to_datasketch


def get_hasher() -> Hasher:
    """PDQ + MinHash как порт ``core.ports.Hasher``."""
    return _hashing.PdqHasher()


# ---------------------------------------------------------------- сведения о моделях


def model_info() -> dict[str, ModelInfo]:
    """Имя и версия каждой модели: ``{"ocr", "pdq", "clip", "minhash"}`` (без загрузки весов CLIP)."""
    return {
        "ocr": _ocr.ocr_model_info(),
        "pdq": _hashing.pdq_model_info(),
        "clip": _clip.clip_model_info(),
        "minhash": _hashing.minhash_model_info(),
    }


def available() -> dict[str, bool]:
    """Что реально доступно в процессе: ``{"ocr", "pdq", "clip", "minhash"}``."""
    return {
        "ocr": _ocr.get_ocr().name != "none",
        "pdq": _hashing.pdq_available(),
        "clip": _clip.clip_available(),
        "minhash": True,
    }


def reset_models() -> None:
    """Сбросить кэш моделей процесса (для тестов и после смены env)."""
    with _OCR_CACHE_LOCK:
        _OCR_CACHE.clear()
    _ocr.reset_ocr()
    _clip.reset_embedder()
