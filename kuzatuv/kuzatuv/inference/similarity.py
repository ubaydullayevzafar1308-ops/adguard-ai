"""Сходство креативов (7.2): ``sim = 0.35 × (1 − hamming/256) + 0.65 × cosine(clip)``, в процентах.

``≥ 88`` — та же кампания, ``72–88`` — вероятно та же, ``< 72`` — разные. Текст: Jaccard по MinHash ``≥ 0.8`` —
та же формулировка (сам Jaccard — ``hashing.jaccard``).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Literal

from kuzatuv.core.ports import PdqHash

__all__ = [
    "IMAGE_PROBABLE_THRESHOLD",
    "IMAGE_SAME_THRESHOLD",
    "PDQ_BITS",
    "PDQ_WEIGHT",
    "CLIP_WEIGHT",
    "TEXT_SAME_THRESHOLD",
    "classify_image_similarity",
    "cosine",
    "hamming",
    "image_similarity",
    "is_same_text",
]

PDQ_BITS = 256
PDQ_WEIGHT = 0.35
CLIP_WEIGHT = 0.65
#: ≥ 88 — та же кампания.
IMAGE_SAME_THRESHOLD = 88.0
#: 72–88 — вероятно та же кампания.
IMAGE_PROBABLE_THRESHOLD = 72.0
#: Jaccard по MinHash ≥ 0.8 — та же формулировка.
TEXT_SAME_THRESHOLD = 0.8

PdqLike = str | bytes | bytearray | int | PdqHash | Sequence[object]


def _pdq_to_int(value: PdqLike) -> int:
    """PDQ в разных представлениях → 256-битное целое.

    Поддерживается: строка из 256 символов '0'/'1' (как в ``bit(256)``), hex-строка из 64 символов,
    32 байта, целое, ``PdqHash``/``PdqResult`` (берётся ``bits``) и кортеж ``(bits, quality)``.
    """
    if isinstance(value, PdqHash):
        value = value.bits
    elif isinstance(value, tuple) and len(value) == 2 and isinstance(value[0], str):
        value = value[0]
    if isinstance(value, bool):
        raise ValueError("Неверный формат PDQ-хеша")
    if isinstance(value, int):
        if value < 0 or value.bit_length() > PDQ_BITS:
            raise ValueError("PDQ-хеш должен быть 256-битным")
        return value
    if isinstance(value, bytes | bytearray | memoryview):
        raw = bytes(value)
        if len(raw) != PDQ_BITS // 8:
            raise ValueError("PDQ-хеш в байтах должен иметь длину 32")
        return int.from_bytes(raw, "big")
    if isinstance(value, str):
        s = value.strip()
        if len(s) == PDQ_BITS and not set(s) - {"0", "1"}:
            return int(s, 2)
        if len(s) == PDQ_BITS // 4:
            try:
                return int(s, 16)
            except ValueError:
                pass
    raise ValueError("Неверный формат PDQ-хеша")


def _pdq_set(value: PdqLike | Sequence[PdqLike]) -> list[int]:
    """Один PDQ-хеш или список вариантов (``hashing.pdq_variants``) → список 256-битных целых."""
    if isinstance(value, list):
        if not value:
            raise ValueError("Пустой список PDQ-хешей")
        return [_pdq_to_int(v) for v in value]
    return [_pdq_to_int(value)]


def hamming(a: PdqLike | list[PdqLike], b: PdqLike | list[PdqLike]) -> int:
    """Расстояние Хэмминга между PDQ-хешами (0..256).

    Каждый аргумент — один хеш или список вариантов одной картинки (``hashing.pdq_variants``): тогда берётся
    минимум по всем парам — расстояние между наилучшим образом совмещёнными кадрами (устойчивость к обрезке).
    """
    return min((x ^ y).bit_count() for x in _pdq_set(a) for y in _pdq_set(b))


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    """Косинусное сходство векторов (−1..1). Векторы CLIP уже L2-нормированы, но нормируем ещё раз."""
    if len(a) != len(b):
        raise ValueError(f"Векторы разной длины: {len(a)} и {len(b)}")
    dot = na = nb = 0.0
    for x, y in zip(a, b, strict=True):
        dot += x * y
        na += x * x
        nb += y * y
    if na == 0.0 or nb == 0.0:
        return 0.0
    return max(-1.0, min(1.0, dot / (math.sqrt(na) * math.sqrt(nb))))


def image_similarity(
    pdq_a: PdqLike | list[PdqLike],
    pdq_b: PdqLike | list[PdqLike],
    clip_a: Sequence[float],
    clip_b: Sequence[float],
) -> float:
    """Сходство двух картинок в процентах 0..100: ``(0.35 × (1 − hamming/256) + 0.65 × cosine) × 100``.

    ``pdq_a``/``pdq_b`` — один хеш (строка '0'/'1', ``PdqResult``, 32 байта, …) или список вариантов
    (``hashing.pdq_variants``; рекомендуется — устойчиво к обрезке, см. ``hamming``).
    Отрицательный косинус может дать отрицательное значение — результат ограничивается снизу нулём.
    """
    pdq_part = 1.0 - hamming(pdq_a, pdq_b) / PDQ_BITS
    sim = (PDQ_WEIGHT * pdq_part + CLIP_WEIGHT * cosine(clip_a, clip_b)) * 100.0
    return round(max(0.0, min(100.0, sim)), 4)


def classify_image_similarity(sim: float) -> Literal["same", "probable", "different"]:
    """``≥ 88`` → ``same`` (та же кампания), ``72–88`` → ``probable``, иначе ``different``."""
    if sim >= IMAGE_SAME_THRESHOLD:
        return "same"
    if sim >= IMAGE_PROBABLE_THRESHOLD:
        return "probable"
    return "different"


def is_same_text(jaccard_value: float) -> bool:
    """Jaccard по MinHash ``≥ 0.8`` — та же формулировка."""
    return jaccard_value >= TEXT_SAME_THRESHOLD
