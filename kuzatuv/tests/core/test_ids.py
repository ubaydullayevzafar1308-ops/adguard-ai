"""UUIDv7 для core.outbox.id."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from kuzatuv.core.ids import uuid7, uuid7_time


def test_version_and_variant() -> None:
    value = uuid7()
    assert value.version == 7
    assert value.variant == "specified in RFC 4122"


def test_monotonic_within_process() -> None:
    values = [uuid7() for _ in range(10_000)]
    assert values == sorted(values)
    assert len(set(values)) == len(values)


def test_embedded_time() -> None:
    before = datetime.now(UTC) - timedelta(seconds=1)
    created = uuid7_time(uuid7())
    assert before <= created <= datetime.now(UTC) + timedelta(seconds=1)


def test_uuid7_time_rejects_other_versions() -> None:
    import uuid

    with pytest.raises(ValueError):
        uuid7_time(uuid.uuid4())
