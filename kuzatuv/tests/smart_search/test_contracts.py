"""События, которые реально публикует smart_search, соответствуют contracts/events/*.json (§4.3 CONVENTIONS)."""

from __future__ import annotations

import json
import re
from pathlib import Path

from sqlalchemy import select

from kuzatuv.core.events import CREATIVE_GROUPED, SOURCE_DISCOVERED, OutboxEvent
from kuzatuv.smart_search import service

CONTRACTS = Path(__file__).resolve().parents[2] / "contracts" / "events"
_TYPES = {"integer": int, "number": (int, float), "string": str, "null": type(None), "boolean": bool}


def _check(value: object, prop: dict, name: str) -> list[str]:
    errors: list[str] = []
    types = prop.get("type")
    types = types if isinstance(types, list) else [types]
    if not any(
        isinstance(value, _TYPES[t]) and not (t in ("integer", "number") and isinstance(value, bool)) for t in types
    ):
        errors.append(f"{name}: {value!r} не {types}")
        return errors
    if "enum" in prop and value not in prop["enum"]:
        errors.append(f"{name}: {value!r} не из {prop['enum']}")
    if isinstance(value, int | float) and not isinstance(value, bool):
        if "minimum" in prop and value < prop["minimum"]:
            errors.append(f"{name}: {value} < {prop['minimum']}")
        if "maximum" in prop and value > prop["maximum"]:
            errors.append(f"{name}: {value} > {prop['maximum']}")
    if isinstance(value, str) and "pattern" in prop and not re.search(prop["pattern"], value):
        errors.append(f"{name}: {value!r} не соответствует {prop['pattern']}")
    return errors


def _validate(data: dict, schema: dict) -> list[str]:
    errors = [f"нет поля {f}" for f in schema["required"] if f not in data]
    for key, value in data.items():
        if key in schema["properties"]:
            errors += _check(value, schema["properties"][key], key)
    return errors


def _schema(event: str) -> dict:
    return json.loads((CONTRACTS / f"{event}.json").read_text(encoding="utf-8"))


def test_contract_examples_valid() -> None:
    for event in (CREATIVE_GROUPED, SOURCE_DISCOVERED):
        schema = _schema(event)
        for example in schema["examples"]:
            assert _validate(example, schema) == [], (event, example)


async def test_published_events_match_contracts(
    db_session, fake_collector, fake_inference, blob_store, helpers
) -> None:  # type: ignore[no-untyped-def]
    h = helpers
    bits, vec = h.random_bits(1), h.random_vector(1)
    a = await blob_store.put(fake_inference.register(h.make_png(1), h.FakeImage(bits, vec)), "image/png")
    b = await blob_store.put(
        fake_inference.register(
            h.make_png(2), h.FakeImage(h.flip_bits(bits, 9), h.blend(vec, h.random_vector(3), 0.1))
        ),
        "image/png",
    )
    fake_collector.add_post(1, "syn_biznes_xabar", "Kanal: @syn_profit_signals", media=[a])
    fake_collector.add_post(2, "syn_kripto_uz", "Kanal t.me/syn_other_chan", media=[b])
    await service.index_post(db_session, 1)
    await service.index_post(db_session, 2)
    events = (await db_session.execute(select(OutboxEvent).order_by(OutboxEvent.id))).scalars().all()
    assert {e.type for e in events} == {CREATIVE_GROUPED, SOURCE_DISCOVERED}
    for e in events:
        assert _validate(e.data, _schema(e.type)) == [], (e.type, e.data)
        assert e.source == "kuzatuv/smart_search"
