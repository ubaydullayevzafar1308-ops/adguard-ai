"""Раздел 8 ТЗ: каждая пара «событие -> слушатель» зарегистрирована в pipeline.

Модули, которых ещё нет в kuzatuv/, пропускаются; как только модуль появился, его подписки обязательны.
"""

from __future__ import annotations

import importlib.util

import pytest

from kuzatuv.core.events import EVENT_PUBLISHERS, EVENT_SUBSCRIBERS
from kuzatuv.workers.pipeline import build_registry

PAIRS = [(event, module) for event, modules in EVENT_SUBSCRIBERS.items() for module in modules]


def test_catalog_covers_all_events() -> None:
    assert set(EVENT_SUBSCRIBERS) == set(EVENT_PUBLISHERS)
    assert len(EVENT_PUBLISHERS) == 13


@pytest.mark.parametrize(("event", "module"), PAIRS, ids=[f"{e}->{m}" for e, m in PAIRS])
def test_listener_registered(event: str, module: str) -> None:
    if importlib.util.find_spec(f"kuzatuv.{module}") is None:
        pytest.skip(f"модуль {module} ещё не создан")
    registry = build_registry(strict=True)
    names = [h.func.__module__ for h in registry.handlers_for(event)]
    assert any(n.startswith(f"kuzatuv.{module}.") for n in names), f"{module} не подписан на {event}"
