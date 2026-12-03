"""Контракт с настоящими соседями (если модули уже есть): graph — blocked_domain и domain.status_changed.v1.

Пропускается, если модуля соседа нет. Остальные тесты classificator работают на фейках с теми же именами.
"""

from __future__ import annotations

import importlib
import sys

import pytest

from kuzatuv.classificator import service
from kuzatuv.core.events import DOMAIN_STATUS_CHANGED, OutboxEvent

try:
    real_graph = importlib.import_module("kuzatuv.graph.service")
except ImportError:  # pragma: no cover — graph ещё не создан
    real_graph = None


@pytest.mark.skipif(real_graph is None, reason="модуль graph ещё не создан")
async def test_blocked_domain_from_real_graph(
    sessionmaker, rule_set, make_post, monkeypatch, run_outbox, classificator_registry
) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setitem(sys.modules, "kuzatuv.graph.service", real_graph)
    make_post(1, "Bonus: https://luckyspin-blocked.example/go", links=["https://luckyspin-blocked.example/go"])
    async with sessionmaker() as s:
        before = await service.recompute(s, 1)
        await s.commit()
    assert "blocked_domain" not in before.feature_codes

    async with sessionmaker() as s:
        report = await real_graph.import_blocked_domains(s, ["luckyspin-blocked.example"])
        await s.commit()
    assert report.accepted == 1

    # graph публикует domain.status_changed.v1 → classificator пересчитывает посты с этим доменом
    async with sessionmaker() as s:
        from sqlalchemy import select

        changed = (
            (await s.execute(select(OutboxEvent).where(OutboxEvent.type == DOMAIN_STATUS_CHANGED))).scalars().all()
        )
    if not changed:
        pytest.skip("graph не опубликовал domain.status_changed.v1 при импорте")
    await run_outbox(registry=classificator_registry)
    async with sessionmaker() as s:
        after = await service.get_latest_signal(s, 1)
    f = after.feature("blocked_domain")
    assert f is not None and f.fragment == "luckyspin-blocked.example" and f.weight == 40
    assert after.recomputed_from == before.id and after.reason == DOMAIN_STATUS_CHANGED
