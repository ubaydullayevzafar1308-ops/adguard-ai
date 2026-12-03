"""Контракты событий: конверт CloudEvents и схемы data в contracts/events/*.json."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from kuzatuv.core.events import EVENT_PUBLISHERS, CloudEvent

CONTRACTS = Path(__file__).resolve().parents[2] / "contracts" / "events"


def test_cloudevent_model_matches_schema() -> None:
    schema = json.loads((CONTRACTS / "cloudevent.json").read_text(encoding="utf-8"))
    assert set(CloudEvent.model_fields) == set(schema["properties"])
    assert set(schema["required"]) <= set(CloudEvent.model_fields)
    example = CloudEvent.model_validate(schema["examples"][0])
    assert example.model_dump(mode="json")["type"] == "ad.flagged.v1"


@pytest.mark.parametrize("path", sorted(CONTRACTS.glob("*.json")), ids=lambda p: p.name)
def test_contract_files_are_valid_json_schema(path: Path) -> None:
    schema = json.loads(path.read_text(encoding="utf-8"))
    assert schema.get("$schema", "").startswith("https://json-schema.org/"), path.name
    assert schema.get("type") == "object", path.name
    if path.name != "cloudevent.json":
        assert path.stem in EVENT_PUBLISHERS, f"{path.name}: тип события не из каталога раздела 8"


# --- сверка contracts/events/<type>.json с таблицей CONVENTIONS §4.3 (просьба core в NOTES.md) ---

CONVENTIONS = Path(__file__).resolve().parents[2] / "docs" / "CONVENTIONS.md"
INT_FIELDS = {"post_id", "channel_id", "signal_id", "case_id", "cluster_id", "group_id", "message_id", "version"}
NUM_FIELDS = {"score", "similarity"}
# поля, у которых в таблице явно указан тип, отличный от правила по умолчанию
SPECIAL_TYPES = {
    ("source.discovered.v1", "post_id"): {"integer", "null"},
    ("ad.flagged.v1", "rule_set_version"): {"integer"},
    ("cluster.updated.v1", "post_ids"): {"array"},
    ("network.found.v1", "post_ids"): {"array"},
    ("domain.status_changed.v1", "old_status"): {"string", "null"},
}


def _conventions_table() -> dict[str, dict]:
    import re

    text = CONVENTIONS.read_text(encoding="utf-8")
    section = text.split("### 4.3", 1)[1].split("\n## ", 1)[0]
    rows: dict[str, dict] = {}
    for line in section.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) != 4 or not cells[0].startswith("`"):
            continue
        event = cells[0].strip("`")
        publishers = tuple(p.strip() for p in cells[1].split(","))
        # обязательные поля — имена в обратных кавычках вне скобок с пояснениями
        fields_cell = re.sub(r"\([^)]*\)", "", cells[3])
        fields = re.findall(r"`([a-z_]+)`", fields_cell)
        rows[event] = {"publishers": publishers, "fields": fields}
    return rows


def _expected_types(event: str, field: str) -> set[str]:
    if (event, field) in SPECIAL_TYPES:
        return SPECIAL_TYPES[(event, field)]
    if field in INT_FIELDS:
        return {"integer"}
    if field in NUM_FIELDS:
        return {"number"}
    return {"string"}


def _schema_types(prop: dict) -> set[str]:
    if "type" in prop:
        t = prop["type"]
        return set(t) if isinstance(t, list) else {t}
    variants = prop.get("anyOf") or prop.get("oneOf") or []
    return {v["type"] for v in variants if "type" in v}


def test_conventions_table_matches_event_catalog() -> None:
    table = _conventions_table()
    assert set(table) == set(EVENT_PUBLISHERS), "таблица §4.3 и каталог событий core расходятся"
    for event, row in table.items():
        assert set(row["publishers"]) == set(EVENT_PUBLISHERS[event]), event
        assert row["fields"], f"{event}: в §4.3 не распознаны обязательные поля"


def _contract_errors(event: str, schema: dict, name: str) -> list[str]:
    row = _conventions_table()[event]
    required = set(schema.get("required", []))
    errors = [f"{name}: в required нет поля {f} из CONVENTIONS §4.3" for f in row["fields"] if f not in required]
    props = schema.get("properties", {})
    for field in row["fields"]:
        if field not in props:
            errors.append(f"{name}: поле {field} не описано в properties")
            continue
        got = _schema_types(props[field])
        expected = _expected_types(event, field)
        if got != expected:
            errors.append(f"{name}: {field} тип {sorted(got)}, по §4.3 ожидается {sorted(expected)}")
        elif expected == {"array"} and props[field].get("items", {}).get("type") != "integer":
            errors.append(f"{name}: {field} — array of integer")
    return errors


def test_contract_checker_detects_mismatch() -> None:
    good = {
        "required": ["post_id", "signal_id", "score", "rule_set_version"],
        "properties": {
            "post_id": {"type": "integer"},
            "signal_id": {"type": "integer"},
            "score": {"type": "number"},
            "rule_set_version": {"type": "integer"},
        },
    }
    assert _contract_errors("ad.flagged.v1", good, "x") == []
    bad = {"required": ["post_id"], "properties": {"post_id": {"type": "string"}}}
    errors = _contract_errors("ad.flagged.v1", bad, "x")
    assert any("signal_id" in e for e in errors) and any("post_id тип" in e for e in errors)
    nullable = {
        "required": ["username", "reason", "post_id"],
        "properties": {"username": {"type": "string"}, "reason": {"type": "string"}, "post_id": {"type": "integer"}},
    }
    assert any("post_id тип" in e for e in _contract_errors("source.discovered.v1", nullable, "x"))


@pytest.mark.parametrize("event", sorted(EVENT_PUBLISHERS))
def test_event_schema_required_matches_conventions(event: str) -> None:
    path = CONTRACTS / f"{event}.json"
    if not path.exists():
        pytest.skip(f"{path.name} ещё не опубликован модулем {EVENT_PUBLISHERS[event]}")
    schema = json.loads(path.read_text(encoding="utf-8"))
    errors = _contract_errors(event, schema, path.name)
    assert not errors, errors
