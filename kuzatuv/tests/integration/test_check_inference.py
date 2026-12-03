"""scripts/check_inference.py — проверка инференса при сборке образа (7.8): реальный OCR в отдельном процессе."""

from __future__ import annotations

import importlib.util
import json
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def ci() -> types.ModuleType:
    spec = importlib.util.spec_from_file_location("check_inference", ROOT / "scripts" / "check_inference.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _py(code: str) -> list[str]:
    return [sys.executable, "-c", code]


def test_probe_survives_native_crash(ci) -> None:  # type: ignore[no-untyped-def]
    ok, detail = ci.probe_ocr(_py("import os; os.abort()"))
    assert not ok and "код" in detail


def test_probe_ok_when_word_found(ci) -> None:  # type: ignore[no-untyped-def]
    payload = json.dumps({"ok": True, "engine": "paddleocr 3.7.0", "words": ["KAZINO", "BONUS"]})
    ok, detail = ci.probe_ocr(_py(f"print('шум'); print({payload!r})"))
    assert ok and "KAZINO" in detail


def test_probe_reports_missing_engine_and_wrong_text(ci) -> None:  # type: ignore[no-untyped-def]
    ok, detail = ci.probe_ocr(_py('print(\'{"ok": false, "reason": "нет движка"}\')'))
    assert not ok and "недоступен" in detail
    bad = json.dumps({"ok": False, "engine": "x 1", "words": ["KAZ1N0"]})
    ok, detail = ci.probe_ocr(_py(f"print({bad!r})"))
    assert not ok and "не найдено" in detail


def test_probe_timeout(ci) -> None:  # type: ignore[no-untyped-def]
    ok, detail = ci.probe_ocr(_py("import time; time.sleep(5)"), timeout=0.5)
    assert not ok and "не ответил" in detail


def test_probe_image_is_banner(ci) -> None:  # type: ignore[no-untyped-def]
    data = ci.probe_image()
    assert data[:2] in (b"\xff\xd8", b"\x89P")


@pytest.fixture
def broken_ocr(ci, monkeypatch):  # type: ignore[no-untyped-def]
    monkeypatch.setattr(ci, "check_core_models", lambda: {"clip": "open_clip"})
    monkeypatch.setattr(ci, "probe_ocr", lambda: (False, "процесс OCR завершился с кодом -11"))
    calls: list[str] = []
    monkeypatch.setattr(ci, "drop_paddleocr", lambda: calls.append("drop"))
    monkeypatch.setattr(ci.subprocess, "run", lambda *a, **k: types.SimpleNamespace(stdout="False\n", returncode=0))
    return calls


def test_require_ocr_fails_build(ci, broken_ocr) -> None:  # type: ignore[no-untyped-def]
    assert ci.main(["--require-ocr"]) == 1
    assert broken_ocr == []


def test_broken_ocr_is_dropped_for_graceful_degradation(ci, broken_ocr) -> None:  # type: ignore[no-untyped-def]
    assert ci.main(["--drop-broken-ocr"]) == 0
    assert broken_ocr == ["drop"]


def test_core_models_failure_fails_build(ci, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    def boom() -> dict[str, str]:
        raise RuntimeError("недоступны: clip")

    monkeypatch.setattr(ci, "check_core_models", boom)
    assert ci.main([]) == 1


@pytest.mark.ml
def test_real_check_in_this_environment(ci) -> None:  # type: ignore[no-untyped-def]
    pytest.importorskip("open_clip")
    pytest.importorskip("pdqhash")
    core = ci.check_core_models()
    assert set(core) == {"pdq", "clip", "minhash"}
