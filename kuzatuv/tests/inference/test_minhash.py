"""MinHash (datasketch, 128 перестановок, шинглы по 3 слова) и Jaccard — без весов моделей."""

from __future__ import annotations

import subprocess
import sys

import pytest

from kuzatuv.inference import service
from kuzatuv.inference.hashing import MINHASH_NUM_PERM, MINHASH_SHINGLE, shingles

AD = (
    "kazino 777 bonus 500 foiz birinchi depozitga promokod SYN1 bilan ro'yxatdan o'ting va "
    "har kuni yutuqlarni oling bizning botimiz orqali tez to'lov kafolatlanadi"
)


def test_parameters_match_tz() -> None:
    assert MINHASH_NUM_PERM == 128
    assert MINHASH_SHINGLE == 3


def test_minhash_returns_bytes_with_model_and_version() -> None:
    mh = service.minhash(AD)
    assert isinstance(mh, bytes)
    assert len(mh) == MINHASH_NUM_PERM * 4
    assert mh.model == "datasketch-minhash"
    assert mh.version and mh.version != "не установлен"


def test_minhash_is_deterministic_in_process_and_across_processes() -> None:
    a = service.minhash(AD)
    assert a == service.minhash(AD)
    code = "from kuzatuv.inference import service; import sys; sys.stdout.write(service.minhash(sys.argv[1]).hex())"
    out = subprocess.run([sys.executable, "-c", code, AD], capture_output=True, text=True, check=True).stdout
    assert out == a.hex()


def test_shingles_are_three_word_windows() -> None:
    assert shingles("Bir ikki uch to'rt") == {"bir ikki uch", "ikki uch to'rt"}
    assert shingles("ikki so'z") == {"ikki so'z"}
    assert shingles("") == set()
    assert shingles("  !!! ") == set()


def test_jaccard_identical_is_one() -> None:
    assert service.jaccard(service.minhash(AD), service.minhash(AD)) == 1.0


def test_jaccard_same_wording_with_small_edit_is_at_least_0_8() -> None:
    edited = AD + " endi"  # одно слово добавлено в конец: 22 из 23 шинглов общие
    j = service.jaccard(service.minhash(AD), service.minhash(edited))
    assert j >= 0.8
    assert service.is_same_text(j)


def test_jaccard_different_texts_is_low() -> None:
    other = "Toshkentda bugun havo bulutli bo'ladi kechqurun yomg'ir yog'ishi kutilmoqda harorat 12 daraja"
    j = service.jaccard(service.minhash(AD), service.minhash(other))
    assert j < 0.2
    assert not service.is_same_text(j)


def test_jaccard_matches_exact_set_jaccard_roughly() -> None:
    a = " ".join(f"w{i}" for i in range(60))
    b = " ".join(f"w{i}" for i in range(20, 80))
    sa, sb = shingles(a), shingles(b)
    exact = len(sa & sb) / len(sa | sb)
    est = service.jaccard(service.minhash(a), service.minhash(b))
    assert abs(est - exact) < 0.15


def test_jaccard_empty_text_is_not_similar_to_anything() -> None:
    empty = service.minhash("")
    assert service.jaccard(empty, empty) == 0.0
    assert service.jaccard(empty, service.minhash(AD)) == 0.0


def test_jaccard_accepts_memoryview_from_db() -> None:
    a = service.minhash(AD)
    assert service.jaccard(memoryview(bytes(a)), bytearray(a)) == 1.0


def test_jaccard_rejects_wrong_size() -> None:
    with pytest.raises(ValueError, match="MinHash"):
        service.jaccard(b"\x00" * 10, service.minhash(AD))


def test_minhash_to_datasketch_roundtrip() -> None:
    a, b = service.minhash(AD), service.minhash(AD + " endi")
    la, lb = service.minhash_to_datasketch(a), service.minhash_to_datasketch(b)
    assert la.jaccard(lb) == pytest.approx(service.jaccard(a, b))


def test_hasher_port_minhash() -> None:
    from kuzatuv.core.ports import Hasher

    hasher = service.get_hasher()
    assert isinstance(hasher, Hasher)
    assert hasher.minhash(AD) == service.minhash(AD)
