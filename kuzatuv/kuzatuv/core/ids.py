"""UUIDv7 (RFC 9562) без внешних зависимостей.

Монотонность внутри процесса: идентификаторы, выданные подряд, строго возрастают
(в одну миллисекунду растёт 12-битный счётчик rand_a). Поэтому `ORDER BY id`
в core.outbox соответствует порядку публикации.
"""

from __future__ import annotations

import os
import threading
import time
import uuid
from datetime import UTC, datetime

_lock = threading.Lock()
_last_ms = 0
_counter = 0


def uuid7() -> uuid.UUID:
    """Новый UUIDv7: 48 бит unix-миллисекунд, версия 7, 12 бит счётчика, вариант RFC, 62 случайных бита."""
    global _last_ms, _counter
    with _lock:
        ms = time.time_ns() // 1_000_000
        if ms > _last_ms:
            _last_ms = ms
            # старт счётчика случайный, но с запасом на рост в пределах миллисекунды
            _counter = int.from_bytes(os.urandom(2), "big") & 0x7FF
        else:
            _counter += 1
            if _counter > 0xFFF:  # переполнение — «занимаем» следующую миллисекунду
                _last_ms += 1
                _counter = 0
        ms = _last_ms
        counter = _counter
    rand_b = int.from_bytes(os.urandom(8), "big") & ((1 << 62) - 1)
    value = (ms & ((1 << 48) - 1)) << 80
    value |= 0x7 << 76
    value |= counter << 64
    value |= 0b10 << 62
    value |= rand_b
    return uuid.UUID(int=value)


def uuid7_time(value: uuid.UUID) -> datetime:
    """Время создания, зашитое в UUIDv7 (UTC, точность — миллисекунда)."""
    if value.version != 7:
        raise ValueError("ожидается UUID версии 7")
    ms = value.int >> 80
    return datetime.fromtimestamp(ms / 1000, tz=UTC)
