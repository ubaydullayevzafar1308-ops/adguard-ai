"""Формула сходства картинок 7.2 на фиксированных векторах (без весов моделей)."""

from __future__ import annotations

import math

import pytest

from kuzatuv.core.ports import PdqHash
from kuzatuv.inference import service
from kuzatuv.inference.schemas import PdqResult

ZEROS = "0" * 256
ONES = "1" * 256
HALF = "1" * 128 + "0" * 128


def unit(*values: float) -> list[float]:
    n = math.sqrt(sum(v * v for v in values))
    return [v / n for v in values]


def test_weights_and_thresholds_from_tz() -> None:
    assert service.PDQ_WEIGHT == 0.35
    assert service.CLIP_WEIGHT == 0.65
    assert service.IMAGE_SAME_THRESHOLD == 88
    assert service.IMAGE_PROBABLE_THRESHOLD == 72
    assert service.TEXT_SAME_THRESHOLD == 0.8


@pytest.mark.parametrize(
    ("pdq_a", "pdq_b", "clip_a", "clip_b", "expected"),
    [
        (ZEROS, ZEROS, [1.0, 0.0], [1.0, 0.0], 100.0),  # идентичные
        (ZEROS, ONES, [1.0, 0.0], [1.0, 0.0], 65.0),  # PDQ полностью разный, CLIP тот же
        (ZEROS, HALF, [1.0, 0.0], [0.0, 1.0], 17.5),  # hamming 128, cosine 0
        (ZEROS, "1" * 26 + "0" * 230, unit(1, 0), unit(0.96, 0.28), 0.35 * (1 - 26 / 256) * 100 + 0.65 * 96),
        (ZEROS, ONES, [1.0, 0.0], [-1.0, 0.0], 0.0),  # отрицательное значение ограничено нулём
    ],
)
def test_image_similarity_formula(pdq_a, pdq_b, clip_a, clip_b, expected) -> None:  # type: ignore[no-untyped-def]
    assert service.image_similarity(pdq_a, pdq_b, clip_a, clip_b) == pytest.approx(expected, abs=1e-3)


def test_formula_matches_explicit_expression() -> None:
    a = "01" * 128
    b = "01" * 100 + "10" * 28  # 56 отличающихся битов
    ca, cb = unit(1, 2, 3, 4), unit(2, 2, 3, 3)
    h = service.hamming(a, b)
    assert h == 56
    cos = sum(x * y for x, y in zip(ca, cb, strict=True))
    expected = (0.35 * (1 - h / 256) + 0.65 * cos) * 100
    assert service.image_similarity(a, b, ca, cb) == pytest.approx(expected, abs=1e-3)


def test_hamming_accepts_all_pdq_representations() -> None:
    bits = "1" * 10 + "0" * 246
    as_int = int(bits, 2)
    as_bytes = as_int.to_bytes(32, "big")
    as_hex = f"{as_int:064x}"
    for value in (bits, as_int, as_bytes, as_hex, PdqHash(bits, 90), PdqResult(bits, 90), (bits, 90)):
        assert service.hamming(value, ZEROS) == 10


def test_hamming_over_variant_lists_takes_minimum() -> None:
    near = "1" * 4 + "0" * 252
    assert service.hamming([ONES, HALF, near], ZEROS) == 4
    assert service.hamming([ONES], [HALF, ZEROS]) == 128
    assert service.image_similarity([ONES, ZEROS], [ZEROS], [1.0], [1.0]) == 100.0


@pytest.mark.parametrize("bad", ["01", "x" * 256, b"\x00" * 31, -1, 1 << 257, True, []])
def test_hamming_rejects_bad_hashes(bad) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(ValueError):
        service.hamming(bad, ZEROS)


def test_cosine() -> None:
    assert service.cosine([1, 0], [1, 0]) == pytest.approx(1.0)
    assert service.cosine([1, 0], [0, 1]) == pytest.approx(0.0)
    assert service.cosine([0, 0], [1, 0]) == 0.0
    assert service.cosine([3, 4], [6, 8]) == pytest.approx(1.0)  # нормирует сам
    with pytest.raises(ValueError):
        service.cosine([1, 0], [1, 0, 0])


@pytest.mark.parametrize(
    ("sim", "label"),
    [(100, "same"), (88, "same"), (87.99, "probable"), (72, "probable"), (71.99, "different"), (0, "different")],
)
def test_classify_thresholds(sim: float, label: str) -> None:
    assert service.classify_image_similarity(sim) == label


def test_pdq_result_unpacks_as_pair_and_keeps_model() -> None:
    r = PdqResult(HALF, 87, model="pdqhash", version="0.2.9")
    bits, quality = r
    assert (bits, quality) == (HALF, 87)
    assert r.bits == HALF and r.quality == 87
    assert (r.model, r.version) == ("pdqhash", "0.2.9")
    assert r.to_port() == PdqHash(HALF, 87)
    with pytest.raises(ValueError):
        PdqResult("01", 50)
