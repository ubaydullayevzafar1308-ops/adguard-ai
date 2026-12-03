"""Фикстуры тестов синтетики: модуль генератора (data/synthetic/make_synthetic.py) и сгенерированный набор."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
GENERATOR = ROOT / "data" / "synthetic" / "make_synthetic.py"


def _load_generator() -> ModuleType:
    name = "kuzatuv_make_synthetic_tests"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, GENERATOR)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="session")
def synth() -> ModuleType:
    return _load_generator()


@pytest.fixture(scope="session")
def generated(synth: ModuleType, tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    base = tmp_path_factory.mktemp("synthetic")
    out, landings = base / "out", base / "landings"
    synth.generate(out, landings)
    return {"out": out, "landings": landings}


@pytest.fixture(scope="session")
def manifest(generated: dict[str, Path]) -> dict[str, Any]:
    return json.loads((generated["out"] / "manifest.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="session")
def posts_by_key(manifest: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {p["key"]: p for p in manifest["posts"]}
