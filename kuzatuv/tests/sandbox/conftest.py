"""Тесты песочницы: пакет ``sandbox/sandbox_service`` подключается из каталога sandbox/ (отдельный сервис)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SANDBOX_DIR = ROOT / "sandbox"
LANDINGS_DIR = SANDBOX_DIR / "landings"

if str(SANDBOX_DIR) not in sys.path:
    sys.path.insert(0, str(SANDBOX_DIR))


@pytest.fixture
def landings_dir() -> Path:
    if not (LANDINGS_DIR / "go.fastprofit.example" / "index.html").exists():
        pytest.fail("Нет sandbox/landings — запустите .venv/bin/python data/synthetic/make_synthetic.py")
    return LANDINGS_DIR
