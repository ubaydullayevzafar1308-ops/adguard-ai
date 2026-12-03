"""Автообнаружение обработчиков (workers/pipeline.py) и сидов (python -m kuzatuv.seed)."""

from __future__ import annotations

import sys
import types

import pytest
from sqlalchemy import func, select

from kuzatuv.core import modules
from kuzatuv.core.events import POST_CAPTURED, HandlerRegistry, OutboxEvent, publish
from kuzatuv.seed import run_seeds
from kuzatuv.workers.pipeline import build_registry


def _fake_module(monkeypatch: pytest.MonkeyPatch, name: str, **parts: types.ModuleType) -> None:
    pkg = types.ModuleType(f"kuzatuv.{name}")
    pkg.__path__ = []  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, f"kuzatuv.{name}", pkg)
    for part, mod in parts.items():
        monkeypatch.setitem(sys.modules, f"kuzatuv.{name}.{part}", mod)
    original = modules.module_names
    monkeypatch.setattr(modules, "module_names", lambda: [*original(), name])


async def test_pipeline_registers_module_handlers(monkeypatch: pytest.MonkeyPatch, sessionmaker, run_outbox) -> None:
    seen: list[str] = []
    handlers = types.ModuleType("kuzatuv.fakemod.handlers")

    async def on_captured(session, event) -> None:
        seen.append(event.subject)

    def register(registry: HandlerRegistry) -> None:
        registry.register(POST_CAPTURED, on_captured, name="fakemod.on_captured")

    handlers.register = register  # type: ignore[attr-defined]
    _fake_module(monkeypatch, "fakemod", handlers=handlers)

    registry = build_registry(strict=True)
    assert "fakemod.on_captured" in [h.name for h in registry.handlers_for(POST_CAPTURED)]

    async with sessionmaker() as s, s.begin():
        await publish(s, POST_CAPTURED, "post/fake/1", {"post_id": 1})
    await run_outbox()  # реестр по умолчанию = автообнаружение
    assert "post/fake/1" in seen


def test_pipeline_strict_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    handlers = types.ModuleType("kuzatuv.badmod.handlers")  # нет register
    _fake_module(monkeypatch, "badmod", handlers=handlers)
    with pytest.raises(TypeError):
        build_registry(strict=True)
    build_registry(strict=False)  # в нестрогом режиме — только лог


async def test_seed_runner(monkeypatch: pytest.MonkeyPatch, sessionmaker) -> None:
    calls: list[str] = []
    seed_async = types.ModuleType("kuzatuv.seedmod_a.seed")
    seed_sync = types.ModuleType("kuzatuv.seedmod_b.seed")

    async def seed_a(session) -> str:
        calls.append("a")
        await publish(session, "seed.done.v1", "seed/a", {})
        return "1 запись"

    def seed_b(session) -> None:
        calls.append("b")

    seed_async.seed = seed_a  # type: ignore[attr-defined]
    seed_sync.seed = seed_b  # type: ignore[attr-defined]
    _fake_module(monkeypatch, "seedmod_a", seed=seed_async)
    _fake_module(monkeypatch, "seedmod_b", seed=seed_sync)

    done = await run_seeds(["seedmod_a", "seedmod_b"])
    assert done == ["seedmod_a", "seedmod_b"] and calls == ["a", "b"]
    async with sessionmaker() as s:  # сид выполнен в своей транзакции и закоммичен
        assert await s.scalar(select(func.count()).select_from(OutboxEvent)) == 1


def test_module_order_graph_before_classificator() -> None:
    """Раздел 7.4 ТЗ: на post.captured.v1 graph пишет улики поста раньше, чем classificator считает сигнал."""
    order = list(modules.MODULE_ORDER)
    assert order == [
        "collector",
        "knowledge",
        "inference",
        "smart_search",
        "graph",
        "classificator",
        "cases",
        "integrator",
    ]
    assert order.index("graph") < order.index("classificator")
    assert order.index("smart_search") < order.index("classificator")


def test_post_captured_graph_handler_runs_before_classificator() -> None:
    """В реальном реестре обработчик graph на post.captured.v1 стоит раньше обработчика classificator."""
    import importlib.util

    for name in ("graph", "classificator"):
        if importlib.util.find_spec(f"kuzatuv.{name}.handlers") is None:
            pytest.skip(f"модуль {name} ещё без handlers.py")
    names = [h.func.__module__ for h in build_registry(strict=True).handlers_for(POST_CAPTURED)]

    def first(module: str) -> int:
        return next(i for i, n in enumerate(names) if n.startswith(f"kuzatuv.{module}."))

    assert first("graph") < first("classificator"), names
    if any(n.startswith("kuzatuv.smart_search.") for n in names):
        assert first("smart_search") < first("classificator"), names


def test_handlers_registered_in_module_order(monkeypatch: pytest.MonkeyPatch) -> None:
    """Порядок обработчиков одного события = порядок модулей из module_names() (MODULE_ORDER)."""

    def make(name: str) -> types.ModuleType:
        mod = types.ModuleType(f"kuzatuv.{name}.handlers")

        async def handler(session, event) -> None:
            return None

        mod.register = lambda registry: registry.register(POST_CAPTURED, handler, name=f"{name}.h")  # type: ignore[attr-defined]
        return mod

    fake = ["zz_graph", "zz_classificator"]
    for name in fake:
        pkg = types.ModuleType(f"kuzatuv.{name}")
        pkg.__path__ = []  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, f"kuzatuv.{name}", pkg)
        monkeypatch.setitem(sys.modules, f"kuzatuv.{name}.handlers", make(name))
    monkeypatch.setattr(modules, "module_names", lambda: fake)
    registered = [h.name for h in build_registry(strict=True).handlers_for(POST_CAPTURED)]
    assert registered == ["zz_graph.h", "zz_classificator.h"]
