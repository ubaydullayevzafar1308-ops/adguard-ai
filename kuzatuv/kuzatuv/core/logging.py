"""Логирование без телефонов и токенов (раздел 10 ТЗ: «Логи без телефонов и токенов»).

Маскируется вся итоговая строка записи — сообщение, текст исключения/traceback (``exc_info``) и
``stack_info``: фильтр заранее пишет замаскированный traceback в ``record.exc_text`` (его используют все
стандартные форматтеры), а форматтер обработчика ещё раз прогоняет готовую строку через ``redact``.
"""

from __future__ import annotations

import logging
import sys

from kuzatuv.core.config import get_settings
from kuzatuv.core.security import redact

__all__ = ["RedactingFilter", "RedactingFormatter", "redact", "setup_logging"]

_EXC_FORMATTER = logging.Formatter()


class RedactingFilter(logging.Filter):
    """Фильтр для обработчиков/логгеров: маскирует сообщение, traceback и stack_info записи."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # pragma: no cover - битые аргументы форматирования
            message = None
        if message is not None:
            redacted = redact(message)
            if redacted != message:
                record.msg = redacted
                record.args = None
        if record.exc_info and not record.exc_text:
            # стандартный Formatter.format использует готовый exc_text и не форматирует exc_info повторно
            record.exc_text = _EXC_FORMATTER.formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = redact(record.exc_text)
        if record.stack_info:
            record.stack_info = redact(record.stack_info)
        return True


class RedactingFormatter(logging.Formatter):
    """Форматтер, маскирующий итоговую строку целиком (страховка поверх ``RedactingFilter``)."""

    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


def setup_logging(level: str | None = None) -> None:
    """Настроить корневой логгер процесса (api, воркеры, CLI) с маскированием чувствительных данных."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(RedactingFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    handler.addFilter(RedactingFilter())
    root = logging.getLogger()
    for existing in list(root.handlers):
        root.removeHandler(existing)
    root.addHandler(handler)
    root.setLevel((level or get_settings().log_level).upper())
    # uvicorn пишет через свои логгеры — пропускаем их через корневой обработчик с фильтром
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        lg = logging.getLogger(name)
        lg.handlers = []
        lg.propagate = True
