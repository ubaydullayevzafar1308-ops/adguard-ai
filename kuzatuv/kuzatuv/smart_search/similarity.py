"""Правила сходства креативов (раздел 7.2 ТЗ) — чистые функции без БД.

* Картинки: ``sim = 0.35 × (1 − hamming/256) + 0.65 × cosine(clip)``, в процентах.
  ``≥ 88`` — та же кампания (``same``), ``72–88`` — вероятно та же (``probable``), иначе ``different``.
* Текст: Jaccard по MinHash ``≥ 0.8`` — та же формулировка.

PDQ-хеш картинки может быть одним (256 символов '0'/'1') или списком вариантов (полная картинка + обрезанные
кадры, ``inference.service.pdq_variants``) — тогда ``hamming`` = минимум по парам (устойчивость к обрезке;
формула ТЗ не меняется).
"""

from __future__ import annotations

import hashlib
import math
import struct
from collections.abc import Sequence
from typing import Literal

PDQ_BITS = 256
PDQ_WEIGHT = 0.35
CLIP_WEIGHT = 0.65
#: ≥ 88 % — та же кампания
IMAGE_SAME_THRESHOLD = 88.0
#: 72–88 % — вероятно та же кампания
IMAGE_PROBABLE_THRESHOLD = 72.0
#: Jaccard по MinHash ≥ 0.8 — та же формулировка
TEXT_SAME_THRESHOLD = 0.8

#: MinHash: 128 перестановок × uint32 (формат inference.service.minhash)
MINHASH_NUM_PERM = 128
#: LSH: 32 полосы по 4 значения — вероятность попасть в кандидаты при Jaccard 0.8 ≈ 1 − (1 − 0.8⁴)³² > 0.9999
LSH_BANDS = 32
LSH_ROWS = MINHASH_NUM_PERM // LSH_BANDS
_EMPTY_SLOT = 0xFFFFFFFF

Level = Literal["same", "probable", "different"]


def pdq_to_int(bits: str) -> int:
    """PDQ из строки '0'/'1' длины 256 → целое."""
    s = bits.strip()
    if len(s) != PDQ_BITS or set(s) - {"0", "1"}:
        raise ValueError("PDQ-хеш должен быть строкой из 256 символов '0'/'1'")
    return int(s, 2)


def _as_set(value: str | Sequence[str]) -> list[int]:
    items = [value] if isinstance(value, str) else list(value)
    if not items:
        raise ValueError("Пустой список PDQ-хешей")
    return [pdq_to_int(v) for v in items]


def hamming(a: str | Sequence[str], b: str | Sequence[str]) -> int:
    """Расстояние Хэмминга 0..256; для списков вариантов — минимум по всем парам."""
    return min((x ^ y).bit_count() for x in _as_set(a) for y in _as_set(b))


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    """Косинусное сходство −1..1."""
    if len(a) != len(b):
        raise ValueError(f"Векторы разной длины: {len(a)} и {len(b)}")
    dot = na = nb = 0.0
    for x, y in zip(a, b, strict=True):
        dot += x * y
        na += x * x
        nb += y * y
    if na == 0.0 or nb == 0.0:
        return 0.0
    return max(-1.0, min(1.0, dot / math.sqrt(na * nb)))


def combine(hamming_distance: int, cosine_similarity: float) -> float:
    """Формула 7.2 в процентах: ``(0.35 × (1 − hamming/256) + 0.65 × cosine) × 100``, ограничено 0..100."""
    if not 0 <= hamming_distance <= PDQ_BITS:
        raise ValueError("hamming должен быть в диапазоне 0..256")
    sim = (PDQ_WEIGHT * (1.0 - hamming_distance / PDQ_BITS) + CLIP_WEIGHT * cosine_similarity) * 100.0
    return round(max(0.0, min(100.0, sim)), 4)


def image_similarity(
    pdq_a: str | Sequence[str], pdq_b: str | Sequence[str], clip_a: Sequence[float], clip_b: Sequence[float]
) -> float:
    """Сходство двух картинок, % (0..100)."""
    return combine(hamming(pdq_a, pdq_b), cosine(clip_a, clip_b))


def image_level(sim: float) -> Level:
    """``≥ 88`` → ``same``; ``72–88`` → ``probable``; иначе ``different``."""
    if sim >= IMAGE_SAME_THRESHOLD:
        return "same"
    if sim >= IMAGE_PROBABLE_THRESHOLD:
        return "probable"
    return "different"


def is_same_text(jaccard: float) -> bool:
    """Jaccard по MinHash ≥ 0.8 — та же формулировка."""
    return jaccard >= TEXT_SAME_THRESHOLD


def level_label(level: str) -> str:
    """Подпись уровня для интерфейса (русский)."""
    return {"same": "та же кампания", "probable": "вероятно та же", "different": "разные"}.get(level, level)


# --------------------------------------------------------------------------- MinHash / LSH


def minhash_values(value: bytes | bytearray | memoryview) -> tuple[int, ...]:
    """MinHash (128 × little-endian uint32 = 512 байт) → кортеж значений."""
    raw = bytes(value)
    if len(raw) != MINHASH_NUM_PERM * 4:
        raise ValueError(f"MinHash должен занимать {MINHASH_NUM_PERM * 4} байт, получено {len(raw)}")
    return struct.unpack(f"<{MINHASH_NUM_PERM}I", raw)


def minhash_is_empty(value: bytes | bytearray | memoryview) -> bool:
    """MinHash пустого текста (ни одного шингла) — все слоты максимальны."""
    return all(v == _EMPTY_SLOT for v in minhash_values(value))


def lsh_bands(value: bytes | bytearray | memoryview) -> list[int]:
    """Ключи LSH-корзин: по одному signed int64 на полосу (номер полосы входит в хеш). Пустой текст → []."""
    values = minhash_values(value)
    if all(v == _EMPTY_SLOT for v in values):
        return []
    keys: list[int] = []
    for band in range(LSH_BANDS):
        chunk = values[band * LSH_ROWS : (band + 1) * LSH_ROWS]
        digest = hashlib.blake2b(struct.pack(f"<I{LSH_ROWS}I", band, *chunk), digest_size=8).digest()
        keys.append(struct.unpack("<q", digest)[0])
    return keys
