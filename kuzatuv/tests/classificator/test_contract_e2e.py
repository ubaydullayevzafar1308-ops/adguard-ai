"""Контракт ad.flagged.v1 (пример раздела 8) и сквозной прогон: collector → post.captured.v1 → сигнал."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select

from kuzatuv.classificator import service
from kuzatuv.core.events import AD_FLAGGED, CloudEvent, OutboxEvent

ROOT = Path(__file__).resolve().parents[2]
CONTRACT = ROOT / "contracts" / "events" / "ad.flagged.v1.json"
TZ_EXAMPLE = {
    "specversion": "1.0",
    "id": "0193a7c2-6f1e-7c4a-9b1e-2d5f0a8c3e11",
    "type": "ad.flagged.v1",
    "source": "kuzatuv/classificator",
    "subject": "post/daryo/139781",
    "time": "2026-12-03T05:31:00Z",
    "data": {"post_id": 1024, "signal_id": 88, "score": 95, "rule_set_version": 3},
}
JSON_TYPES = {"integer": int, "number": (int, float), "string": str, "boolean": bool}


def _validate(schema: dict, data: dict) -> None:
    """Минимальная проверка по JSON Schema (required, type, minimum/maximum) — без внешних зависимостей."""
    assert schema["type"] == "object" and isinstance(data, dict)
    for key in schema["required"]:
        assert key in data, key
    for key, value in data.items():
        prop = schema["properties"].get(key)
        assert prop is not None, key
        assert isinstance(value, JSON_TYPES[prop["type"]]) and not isinstance(value, bool), key
        if "minimum" in prop:
            assert value >= prop["minimum"], key
        if "maximum" in prop:
            assert value <= prop["maximum"], key


def test_contract_matches_tz_example() -> None:
    schema = json.loads(CONTRACT.read_text(encoding="utf-8"))
    assert schema["$schema"].startswith("https://json-schema.org/")
    assert schema["required"] == ["post_id", "signal_id", "score", "rule_set_version"]
    event = CloudEvent.model_validate(TZ_EXAMPLE)
    assert event.source == "kuzatuv/classificator"
    _validate(schema, event.data)
    _validate(schema, schema["examples"][0])


async def test_real_collector_to_signal(
    sessionmaker, rule_set, neighbors, blob_store, run_outbox, classificator_registry
) -> None:  # type: ignore[no-untyped-def]
    """Синтетическая страница t.me/s → collector.ingest_page_html → post.captured.v1 → сигналы и ad.flagged."""
    from kuzatuv.collector import service as collector

    html = (ROOT / "data" / "synthetic" / "out" / "pages" / "syn_kino_tv.html").read_text(encoding="utf-8")
    async with sessionmaker() as s:
        report = await collector.ingest_page_html(s, "syn_kino_tv", html, datetime(2026, 12, 3, tzinfo=UTC))
        await s.commit()
    assert report.created > 0

    result = await run_outbox(registry=classificator_registry)
    assert result.failed == 0

    async with sessionmaker() as s:
        posts = await collector.list_posts(s, channel="syn_kino_tv", include_stubs=False)
        signals = await service.get_latest_signals(s, [p.id for p in posts])
        assert posts and set(signals) == {p.id for p in posts}
        kazino = [p for p in posts if "kazino" in (p.text_raw or "").lower()]
        assert kazino, "на странице есть реклама казино"
        for p in kazino:
            sig = signals[p.id]
            assert "forbidden_topic" in sig.feature_codes and sig.status in ("yellow", "red")
        flagged = (await s.execute(select(OutboxEvent).where(OutboxEvent.type == AD_FLAGGED))).scalars().all()
        schema = json.loads(CONTRACT.read_text(encoding="utf-8"))
        red = {pid for pid, sig in signals.items() if sig.status == "red"}
        assert {e.data["post_id"] for e in flagged} == red
        for e in flagged:
            _validate(schema, e.data)
            post = next(p for p in posts if p.id == e.data["post_id"])
            assert e.subject == f"post/syn_kino_tv/{post.message_id}"
