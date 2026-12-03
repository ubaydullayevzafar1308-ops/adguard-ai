"""Юнит-тесты правил сходства 7.2 (раздел 11: «сходство картинок»), MinHash/LSH и разбора упоминаний — без БД."""

from __future__ import annotations

import math
from types import SimpleNamespace

import pytest

from kuzatuv.inference import service as inference
from kuzatuv.smart_search import service
from kuzatuv.smart_search import similarity as sim

ZEROS = "0" * 256
ONES = "1" * 256


def _bits_with(ones: int) -> str:
    return "1" * ones + "0" * (256 - ones)


def test_formula_constants() -> None:
    assert sim.PDQ_WEIGHT == 0.35 and sim.CLIP_WEIGHT == 0.65
    assert sim.IMAGE_SAME_THRESHOLD == 88.0
    assert sim.IMAGE_PROBABLE_THRESHOLD == 72.0
    assert sim.TEXT_SAME_THRESHOLD == 0.8


@pytest.mark.parametrize(
    ("ham", "cos", "expected"),
    [
        (0, 1.0, 100.0),
        (256, 0.0, 0.0),
        (64, 0.9, 84.75),  # 0.35 × 0.75 + 0.65 × 0.9 = 0.8475
        (32, 0.95, 92.375),  # 0.35 × 0.875 + 0.65 × 0.95
        (128, 0.5, 50.0),  # 0.35 × 0.5 + 0.65 × 0.5
        (0, 0.0, 35.0),
        (256, 1.0, 65.0),
        (200, -0.5, 0.0),  # отрицательное значение ограничивается нулём
    ],
)
def test_formula_fixed_values(ham: int, cos: float, expected: float) -> None:
    assert sim.combine(ham, cos) == pytest.approx(expected, abs=1e-6)


def test_image_similarity_on_fixed_vectors() -> None:
    a = [1.0, 0.0, 0.0, 0.0]
    b = [math.cos(math.radians(25)), math.sin(math.radians(25)), 0.0, 0.0]  # cosine ≈ 0.9063
    value = sim.image_similarity(ZEROS, _bits_with(16), a, b)
    expected = (0.35 * (1 - 16 / 256) + 0.65 * math.cos(math.radians(25))) * 100
    assert value == pytest.approx(expected, abs=1e-3)
    assert sim.image_level(value) == "same"
    # то же через функцию inference (формула ТЗ одна)
    assert value == pytest.approx(inference.image_similarity(ZEROS, _bits_with(16), a, b), abs=1e-3)


def test_hamming_and_variants() -> None:
    assert sim.hamming(ZEROS, ONES) == 256
    assert sim.hamming(ZEROS, _bits_with(10)) == 10
    # списки вариантов — минимум по всем парам (устойчивость к обрезке)
    assert sim.hamming([ONES, _bits_with(250)], [ZEROS, _bits_with(3)]) == 247
    assert sim.hamming([ONES, _bits_with(5)], ZEROS) == 5
    with pytest.raises(ValueError):
        sim.hamming("01", ZEROS)
    with pytest.raises(ValueError):
        sim.hamming([], ZEROS)


def test_cosine() -> None:
    assert sim.cosine([1, 0], [1, 0]) == pytest.approx(1.0)
    assert sim.cosine([1, 0], [0, 1]) == pytest.approx(0.0)
    assert sim.cosine([1, 0], [-1, 0]) == pytest.approx(-1.0)
    assert sim.cosine([0, 0], [1, 0]) == 0.0
    with pytest.raises(ValueError):
        sim.cosine([1, 0], [1, 0, 0])


@pytest.mark.parametrize(
    ("value", "level"),
    [(100, "same"), (88.0, "same"), (87.999, "probable"), (80, "probable"), (72.0, "probable"), (71.99, "different")],
)
def test_levels(value: float, level: str) -> None:
    assert sim.image_level(value) == level
    assert service.image_level(value) == level


def test_level_labels_russian() -> None:
    assert sim.level_label("same") == "та же кампания"
    assert sim.level_label("probable") == "вероятно та же"
    assert sim.level_label("different") == "разные"


def test_text_threshold() -> None:
    assert sim.is_same_text(0.8)
    assert sim.is_same_text(1.0)
    assert not sim.is_same_text(0.79)


# --------------------------------------------------------------------------- MinHash / LSH

TEXT = (
    "Yangi kazino ochildi! Ro'yxatdan o'ting va 500 000 so'm bonus oling. Promokod LUCKY777, "
    "batafsil botda. Har kuni yutuqlar va keshbek, kafolatlangan to'lovlar"
)


def test_minhash_128_permutations_and_3_word_shingles() -> None:
    value = inference.minhash(TEXT)
    assert isinstance(value, bytes) and len(value) == 128 * 4  # 128 перестановок × uint32
    assert len(sim.minhash_values(value)) == 128
    assert inference.shingles("a b c d") == {"a b c", "b c d"}  # шинглы по 3 слова
    assert len(sim.lsh_bands(value)) == sim.LSH_BANDS == 32


def test_lsh_bands_deterministic_and_empty() -> None:
    a = inference.minhash(TEXT)
    assert sim.lsh_bands(a) == sim.lsh_bands(inference.minhash(TEXT))
    assert sim.lsh_bands(inference.minhash("")) == []
    assert sim.minhash_is_empty(inference.minhash(""))
    assert not sim.minhash_is_empty(a)
    with pytest.raises(ValueError):
        sim.lsh_bands(b"short")


def test_similar_texts_share_lsh_band_and_pass_jaccard() -> None:
    a = inference.minhash(service.normalize_for_index(TEXT))
    b = inference.minhash(service.normalize_for_index(TEXT + " Tez orada!"))
    jac = inference.jaccard(a, b)
    assert jac >= 0.8
    assert set(sim.lsh_bands(a)) & set(sim.lsh_bands(b))
    other = inference.minhash(service.normalize_for_index("Ob-havo: ertaga Toshkentda yomg'ir, harorat +5 daraja."))
    assert inference.jaccard(a, other) < 0.8


def test_normalize_for_index_masks_phones_and_transliterates() -> None:
    out = service.normalize_for_index("Звоните +998 90 123-45-67! КАЗИНО к@зино")
    assert "1234567" not in out.replace(" ", "").replace("-", "")
    assert "123" not in out
    assert "kazino" in out
    # кириллица и латиница дают одну форму
    assert service.normalize_for_index("Yangi kazino ochildi") == service.normalize_for_index("Янги казино очилди")


# --------------------------------------------------------------------------- упоминания каналов


def test_mentioned_channels() -> None:
    post = SimpleNamespace(
        username="syn_biznes_xabar",
        text_raw="Signal kanal: @syn_profit_signals, bot @syn_profit_bot. Biz: @syn_biznes_xabar. https://t.me/joinchat/abc",
        links=["https://t.me/other_channel", "https://fastprofit.example/x", "https://t.me/s/third_chan/12"],
        mentions=["syn_profit_signals", "fwd_source", "syn_profit_bot"],
    )
    got = dict(service.mentioned_channels(post))
    assert got == {
        "other_channel": "link",
        "third_chan": "link",
        "syn_profit_signals": "mention",
        "fwd_source": "forward",
    }


def test_mentioned_channels_ignores_emails_and_short_names() -> None:
    post = SimpleNamespace(
        username="x_chan", text_raw="mail info@example.com, @abc, t.me/share/url", links=[], mentions=[]
    )
    assert service.mentioned_channels(post) == []
