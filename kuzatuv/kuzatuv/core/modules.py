"""Автообнаружение модулей: общим файлам (api/main.py, workers/pipeline.py, seed.py, migrations/env.py)
не нужно знать о модулях — они находят ``kuzatuv/<module>/<part>.py`` сами.

* ``api.py``      -> атрибут ``router`` (fastapi.APIRouter) подключается в приложение;
* ``handlers.py`` -> функция ``register(registry)`` вызывается в pipeline;
* ``seed.py``     -> функция ``seed(session)`` (async или sync) вызывается ``python -m kuzatuv.seed``;
* ``models.py``   -> импортируется Alembic для autogenerate.

Порядок модулей — ``MODULE_ORDER`` (порядок сидов и обработчиков одного события); прочие пакеты — по алфавиту после них.
"""

from __future__ import annotations

import importlib
import logging
import pkgutil
from dataclasses import dataclass
from types import ModuleType

import kuzatuv
from kuzatuv.core.config import get_settings

log = logging.getLogger(__name__)

#: Пакеты kuzatuv, которые не являются модулями предметной области.
NON_MODULE_PACKAGES = frozenset({"core", "api", "workers", "integration", "frontend", "synthetic_sandbox"})

#: Порядок модулей. Он же — порядок сидов и порядок обработчиков одного события в pipeline
#: (``build_registry`` регистрирует ``handlers.py`` в этом порядке). Важно:
#: * каналы (collector) и правила (knowledge) — раньше остальных сидов;
#: * smart_search и graph — раньше classificator: на ``post.captured.v1`` graph сначала записывает улики поста
#:   (конечные домены после редиректов, промокоды, боты), и только потом classificator считает сигнал —
#:   иначе признаки ``blocked_domain`` (по конечному домену) и ``shared_promo_or_bot`` (раздел 7.4 ТЗ) теряются.
MODULE_ORDER: tuple[str, ...] = (
    "collector",
    "knowledge",
    "inference",
    "smart_search",
    "graph",
    "classificator",
    "cases",
    "integrator",
)


def module_names() -> list[str]:
    """Имена пакетов-модулей в ``kuzatuv/`` с учётом KUZATUV_MODULES и порядка MODULE_ORDER."""
    found = {
        info.name
        for info in pkgutil.iter_modules(kuzatuv.__path__)
        if info.ispkg and info.name not in NON_MODULE_PACKAGES and not info.name.startswith("_")
    }
    enabled = get_settings().enabled_modules
    if enabled is not None:
        found &= enabled
    ordered = [m for m in MODULE_ORDER if m in found]
    ordered += sorted(found - set(ordered))
    return ordered


@dataclass(frozen=True)
class DiscoveredPart:
    module: str
    part: ModuleType


def discover(part: str, *, strict: bool | None = None) -> list[DiscoveredPart]:
    """Импортировать ``kuzatuv.<module>.<part>`` для всех модулей, где такой файл есть.

    Отсутствие файла — норма (модуль без API и т.п.). Ошибка импорта существующего файла:
    при ``strict`` (по умолчанию KUZATUV_DISCOVERY_STRICT=true) — исключение, иначе лог ERROR и пропуск.
    """
    strict = get_settings().kuzatuv_discovery_strict if strict is None else strict
    result: list[DiscoveredPart] = []
    for name in module_names():
        dotted = f"kuzatuv.{name}.{part}"
        try:
            mod = importlib.import_module(dotted)
        except ModuleNotFoundError as exc:
            if exc.name in (dotted, f"kuzatuv.{name}"):
                continue
            if strict:
                raise
            log.exception("Не удалось импортировать %s — модуль пропущен", dotted)
            continue
        except Exception:
            if strict:
                raise
            log.exception("Не удалось импортировать %s — модуль пропущен", dotted)
            continue
        result.append(DiscoveredPart(module=name, part=mod))
    return result
