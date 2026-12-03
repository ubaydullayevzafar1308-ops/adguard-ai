"""M12: ``python -m kuzatuv.classificator.recalibrate`` — логистическая регрессия по меткам → черновики правил."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from pathlib import Path

from sqlalchemy import select

from kuzatuv.classificator import recalibrate as rc
from kuzatuv.classificator import service
from kuzatuv.classificator.models import Label, Signal
from kuzatuv.core.db import utcnow

ROOT = Path(__file__).resolve().parents[2]


def _features(*codes: str) -> list[dict]:
    return [{"code": c, "weight": 10, "rule_id": 1, "fragment": c, "source": "text"} for c in codes]


async def _synthetic_labels(session) -> None:  # type: ignore[no-untyped-def]
    """Синтетическая разметка: forbidden_topic почти всегда нарушение, no_reklama_mark — слабый признак,
    supplement_discount — чаще ок; promise в разметке не встречается."""
    rows: list[tuple[tuple[str, ...], str]] = []
    rows += [(("forbidden_topic", "no_reklama_mark"), "violation")] * 12
    rows += [(("forbidden_topic",), "violation")] * 6
    rows += [(("forbidden_topic",), "ok")] * 1
    rows += [(("no_reklama_mark",), "ok")] * 10
    rows += [(("no_reklama_mark",), "violation")] * 4
    rows += [(("supplement_discount", "no_reklama_mark"), "ok")] * 5
    rows += [(("obfuscation", "forbidden_topic"), "violation")] * 3
    rows += [((), "ok")] * 4
    for pid, (codes, label) in enumerate(rows, start=1):
        session.add(
            Signal(
                post_id=pid,
                score=0,
                status="green",
                rule_set_version=1,
                features=_features(*codes),
                context={},
                created_at=utcnow(),
            )
        )
        session.add(Label(post_id=pid, label=label, by_user="inspector", at=utcnow()))
    await session.flush()


def test_scale_coefficients() -> None:
    assert rc.scale_coefficients({"a": 2.0, "b": 1.0, "c": -0.5}) == {"a": 40, "b": 20, "c": 0}
    assert rc.scale_coefficients({"a": -1.0}) == {"a": 0}
    assert rc.WEIGHT_SCALE_MAX == 40


async def test_recalibrate_creates_drafts_only(db_session, rule_set, neighbors) -> None:  # type: ignore[no-untyped-def]
    from kuzatuv.knowledge import service as knowledge

    await _synthetic_labels(db_session)
    active_before = {(r.code, r.weight, r.id) for r in await knowledge.list_rules(db_session, status="active")}

    report = await rc.recalibrate(db_session)
    assert report.ok, report.message
    assert report.samples == 45 and report.violations == 25 and report.oks == 20
    by_feature = {w.feature: w for w in report.weights}
    assert set(by_feature) == set(rc.FEATURES)
    trained = [w for w in report.weights if w.new_weight is not None]
    assert trained and all(0 <= w.new_weight <= 40 for w in trained)
    assert max(w.new_weight for w in trained) == 40
    assert by_feature["forbidden_topic"].new_weight > by_feature["no_reklama_mark"].new_weight
    assert by_feature["supplement_discount"].new_weight == 0  # признак «ок» → вес 0
    assert by_feature["promise"].new_weight is None and "нет данных" in by_feature["promise"].note

    # активные правила не изменились; появились черновики от recalibrate
    active_after = {(r.code, r.weight, r.id) for r in await knowledge.list_rules(db_session, status="active")}
    assert active_after == active_before
    drafts = await knowledge.list_rules(db_session, status="draft")
    assert drafts and all(d.created_by == "recalibrate" for d in drafts)
    assert len(drafts) == report.drafts_created
    assert {d.id for d in drafts} == {
        w.draft_rule_id for w in trained if w.draft_rule_id and w.new_weight != w.current_weight
    }
    assert all(0 <= d.weight <= 40 for d in drafts)

    # повторный запуск не плодит одинаковые черновики
    again = await rc.recalibrate(db_session)
    assert again.ok and again.drafts_created == 0
    text = rc.format_report(again)
    assert "forbidden_topic" in text and "Действующие правила не изменены" in text


async def test_recalibrate_dry_run_and_not_enough_data(db_session, rule_set, neighbors) -> None:  # type: ignore[no-untyped-def]
    from kuzatuv.knowledge import service as knowledge

    report = await rc.recalibrate(db_session)
    assert not report.ok and "Недостаточно" in report.message

    for pid in range(1, 12):
        await service.add_label(db_session, pid, "violation", "inspector")
        db_session.add(
            Signal(
                post_id=pid,
                score=40,
                status="yellow",
                rule_set_version=1,
                features=_features("forbidden_topic"),
                context={},
                created_at=utcnow(),
            )
        )
    await db_session.flush()
    report = await rc.recalibrate(db_session)
    assert not report.ok and "обоих классов" in report.message

    await _synthetic_labels(db_session)  # перезапишет метки постов 1..11 (последняя метка поста)
    report = await rc.recalibrate(db_session, dry_run=True)
    assert report.ok and report.dry_run and report.drafts_created == 0
    assert await knowledge.list_rules(db_session, status="draft") == []


async def test_recalibrate_cli(sessionmaker, rule_set, test_database_url, tmp_path) -> None:  # type: ignore[no-untyped-def]
    async with sessionmaker() as s:
        await _synthetic_labels(s)
        await s.commit()
    report_path = tmp_path / "recalibrate.json"
    env = {**os.environ, "DATABASE_URL": test_database_url, "PYTHONPATH": str(ROOT)}
    proc = await asyncio.to_thread(
        subprocess.run,
        [sys.executable, "-m", "kuzatuv.classificator.recalibrate", "--report", str(report_path)],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert "Пересчёт весов признаков" in proc.stdout and "forbidden_topic" in proc.stdout
    assert report_path.exists() and '"drafts_created"' in report_path.read_text(encoding="utf-8")
    async with sessionmaker() as s:
        from kuzatuv.knowledge import service as knowledge

        drafts = await knowledge.list_rules(s, status="draft")
        assert drafts and {d.created_by for d in drafts} == {"recalibrate"}
        assert (await s.execute(select(Label))).scalars().first() is not None
