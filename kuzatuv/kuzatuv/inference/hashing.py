"""Хеши: PDQ картинок (pdqhash) и MinHash текста (datasketch) — 7.8, 7.2.

* ``pdq(image)`` → ``PdqResult(bits, quality)``: 256 бит строкой '0'/'1' (для ``bit(256)``) и качество 0..100.
* ``minhash(text)`` → ``MinHashBytes``: 128 перестановок, шинглы по 3 слова, фиксированный seed (детерминизм
  между процессами). Формат: 128 значений little-endian uint32 (512 байт).
* ``jaccard(a, b)`` → оценка сходства Жаккара 0..1 по двум сериализованным MinHash.
"""

from __future__ import annotations

import re

import numpy as np
from PIL import Image

from kuzatuv.core.ports import PdqHash

from ._common import load_image, package_version
from .schemas import MinHashBytes, ModelInfo, PdqResult

__all__ = [
    "MINHASH_NUM_PERM",
    "MINHASH_SEED",
    "MINHASH_SHINGLE",
    "PdqHasher",
    "jaccard",
    "minhash",
    "minhash_model_info",
    "minhash_to_datasketch",
    "pdq",
    "pdq_available",
    "pdq_model_info",
    "pdq_variants",
    "shingles",
]

MINHASH_NUM_PERM = 128
MINHASH_SHINGLE = 3
MINHASH_SEED = 1
MINHASH_SCHEME = "affine32"
_MAX_HASH = 0xFFFFFFFF  # значение «пустого» слота MinHash (нет ни одного шингла)
_WORD_RE = re.compile(r"[^\W_]+(?:'[^\W_]+)*", re.UNICODE)

#: Перед PDQ большие картинки уменьшаются до этой длинной стороны (PDQ всё равно работает на 64×64 после
#: фильтра Ярошевского; уменьшение экономит CPU и не меняет хеш заметно).
PDQ_MAX_SIDE = 1024


# ---------------------------------------------------------------- PDQ


def pdq_available() -> bool:
    try:
        import pdqhash  # noqa: F401
    except ImportError:
        return False
    return True


def pdq_model_info() -> ModelInfo:
    return ModelInfo(name="pdqhash", version=package_version("pdqhash"), extra={"bits": "256"})


def _pdq_module():
    try:
        import pdqhash
    except ImportError as exc:
        raise RuntimeError("PDQ недоступен: не установлен пакет pdqhash (extra ml)") from exc
    return pdqhash


def _prepare(image: bytes | Image.Image, max_side: int) -> Image.Image:
    img = load_image(image)
    if max(img.size) > max_side:
        img = img.copy()
        img.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    return img


def _pdq_of(pdqhash, img: Image.Image) -> PdqResult:
    arr = np.ascontiguousarray(np.asarray(img, dtype=np.uint8))
    vector, quality = pdqhash.compute(arr)
    bits = "".join("1" if b else "0" for b in np.asarray(vector).astype(bool).tolist())
    info = pdq_model_info()
    return PdqResult(bits, int(quality), model=info.name, version=info.version)


def pdq(image: bytes | Image.Image) -> PdqResult:
    """PDQ-хеш картинки: ``(bits, quality)`` + имя/версия модели. Нет pdqhash → ``RuntimeError``."""
    pdqhash = _pdq_module()
    return _pdq_of(pdqhash, _prepare(image, PDQ_MAX_SIDE))


#: Доли обрезки для вариантов PDQ: симметричные (с каждой стороны) и с одной стороны.
PDQ_SYMMETRIC_CROPS = (0.02, 0.04, 0.06, 0.08, 0.10, 0.12)
PDQ_ONE_SIDE_CROPS = (0.05, 0.10, 0.15)
#: Длинная сторона картинки перед вычислением вариантов (скорость; PDQ всё равно сводит к 64×64).
PDQ_VARIANTS_MAX_SIDE = 512


def _crop_boxes(w: int, h: int) -> list[tuple[int, int, int, int]]:
    boxes = []
    for f in PDQ_SYMMETRIC_CROPS:
        boxes.append((round(w * f), round(h * f), round(w * (1 - f)), round(h * (1 - f))))
    for f in PDQ_ONE_SIDE_CROPS:
        boxes += [
            (0, round(h * f), w, h),  # срезан верх
            (0, 0, w, round(h * (1 - f))),  # срезан низ
            (round(w * f), 0, w, h),  # срезана левая часть
            (0, 0, round(w * (1 - f)), h),  # срезана правая часть
        ]
    return boxes


def pdq_variants(image: bytes | Image.Image) -> list[PdqResult]:
    """PDQ полной картинки (первый элемент, тот же, что ``pdq()``) + PDQ её обрезанных вариантов.

    PDQ чувствителен к обрезке (сдвиг кадра на 2–5 % даёт расстояние Хэмминга 40–100 из 256), поэтому для
    сравнения креативов «оригинал / обрезка» ``similarity.image_similarity`` принимает списки вариантов и берёт
    расстояние Хэмминга между наилучшим образом совмещёнными вариантами (минимум по парам). Формула 7.2
    не меняется: ``0.35 × (1 − hamming/256) + 0.65 × cosine``.
    Варианты: обрезка 2–12 % с каждой стороны (шаг 2 %) и 5/10/15 % с одной стороны — всего 19 хешей.
    """
    pdqhash = _pdq_module()
    full = _pdq_of(pdqhash, _prepare(image, PDQ_MAX_SIDE))
    img = _prepare(image, PDQ_VARIANTS_MAX_SIDE)
    w, h = img.size
    out = [full]
    for box in _crop_boxes(w, h):
        if box[2] - box[0] >= 8 and box[3] - box[1] >= 8:
            out.append(_pdq_of(pdqhash, img.crop(box)))
    return out


class PdqHasher:
    """Реализация порта ``core.ports.Hasher``: PDQ (pdqhash) + MinHash (datasketch)."""

    def pdq(self, image: bytes) -> PdqHash:
        return pdq(image).to_port()

    def minhash(self, text: str) -> bytes:
        return minhash(text)

    def model_info(self) -> dict[str, ModelInfo]:
        return {"pdq": pdq_model_info(), "minhash": minhash_model_info()}


# ---------------------------------------------------------------- MinHash


def minhash_model_info() -> ModelInfo:
    return ModelInfo(
        name="datasketch-minhash",
        version=package_version("datasketch"),
        extra={
            "num_perm": str(MINHASH_NUM_PERM),
            "shingle_words": str(MINHASH_SHINGLE),
            "seed": str(MINHASH_SEED),
            "scheme": MINHASH_SCHEME,
        },
    )


def shingles(text: str, size: int = MINHASH_SHINGLE) -> set[str]:
    """Шинглы по ``size`` слов. Слова — последовательности букв/цифр (апостроф внутри слова сохраняется:
    ``mo'jiza``). Текст короче ``size`` слов даёт один шингл из всех слов; пустой текст — пустое множество.

    Нормализацию (транслитерация, деобфускация) делает вызывающий через ``core.text.normalize``;
    здесь только нижний регистр и разбиение на слова.
    """
    words = _WORD_RE.findall((text or "").lower())
    if not words:
        return set()
    if len(words) < size:
        return {" ".join(words)}
    return {" ".join(words[i : i + size]) for i in range(len(words) - size + 1)}


def _new_minhash():
    from datasketch import MinHash

    return MinHash(num_perm=MINHASH_NUM_PERM, seed=MINHASH_SEED, scheme=MINHASH_SCHEME)


def minhash(text: str) -> MinHashBytes:
    """MinHash текста (128 перестановок, шинглы по 3 слова) → ``bytes`` (512 байт) + имя/версия."""
    mh = _new_minhash()
    items = shingles(text)
    if items:
        mh.update_batch([s.encode("utf-8") for s in sorted(items)])
    data = np.asarray(mh.hashvalues, dtype="<u4").tobytes()
    info = minhash_model_info()
    return MinHashBytes(data, model=info.name, version=info.version)


def _decode(value: bytes | bytearray | memoryview) -> np.ndarray:
    raw = bytes(value)
    if len(raw) != MINHASH_NUM_PERM * 4:
        raise ValueError(f"Неверный размер MinHash: {len(raw)} байт, ожидалось {MINHASH_NUM_PERM * 4}")
    return np.frombuffer(raw, dtype="<u4")


def jaccard(a: bytes | bytearray | memoryview, b: bytes | bytearray | memoryview) -> float:
    """Оценка сходства Жаккара 0..1 по двум MinHash из ``minhash()``.

    Пустой текст (ни одного шингла) ни на что не похож: результат 0.0 (иначе два пустых поста были бы
    «одной формулировкой»).
    """
    ha, hb = _decode(a), _decode(b)
    if bool(np.all(ha == _MAX_HASH)) or bool(np.all(hb == _MAX_HASH)):
        return 0.0
    return float(np.count_nonzero(ha == hb)) / float(MINHASH_NUM_PERM)


def minhash_to_datasketch(value: bytes | bytearray | memoryview):
    """Сериализованный MinHash → ``datasketch.LeanMinHash`` (например, для ``MinHashLSH`` в smart_search)."""
    from datasketch import LeanMinHash

    return LeanMinHash(seed=MINHASH_SEED, hashvalues=_decode(value).astype(np.uint32), scheme=MINHASH_SCHEME)
