"""Политика песочницы: какие URL можно открыть и что делать с каждым запросом страницы.

Чистые функции без Playwright — тестируются без браузера (tests/sandbox/test_policy.py).

Правила (раздел 7.5 и 10 ТЗ):

* открываются только ``http``/``https`` URL длиной до 2048 символов;
* хосты синтетической зоны (``*.example``) обслуживаются локально из каталога лендингов
  (перехват запроса в Playwright, без DNS и сети);
* запросы к внутренним адресам (localhost, частные/служебные IP, однословные имена вроде ``postgres``)
  блокируются — песочница не должна ходить во внутреннюю сеть;
* любые запросы, кроме ``GET``/``HEAD``/``OPTIONS``, блокируются: формы не отправляются, данные не уходят;
* счётчики аналитики (Метрика, GA/GTM, FB Pixel) не загружаются: трекеры определяются по HTML,
  исполнять их чужой код и «накручивать» статистику не нужно.
"""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass
from enum import StrEnum
from urllib.parse import urlsplit

MAX_URL_LENGTH = 2048
ALLOWED_SCHEMES = frozenset({"http", "https"})
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
# Схемы подресурсов, которые браузер обрабатывает сам, без сети.
INTERNAL_SCHEMES = frozenset({"data", "blob", "about"})

DEFAULT_LOCAL_ZONES: tuple[str, ...] = ("example",)

TRACKER_HOSTS: tuple[str, ...] = (
    "mc.yandex.ru",
    "mc.yandex.com",
    "mc.webvisor.org",
    "googletagmanager.com",
    "google-analytics.com",
    "analytics.google.com",
    "connect.facebook.net",
    "facebook.com",
    "doubleclick.net",
)


class Action(StrEnum):
    LOCAL = "local"  # отдать файл из каталога лендингов
    CONTINUE = "continue"  # пропустить запрос в сеть
    ABORT = "abort"  # заблокировать


@dataclass(frozen=True)
class Decision:
    action: Action
    reason: str = ""


class UrlError(ValueError):
    """Недопустимый URL для открытия в песочнице (текст — на русском)."""


def host_of(url: str) -> str:
    try:
        host = urlsplit(url).hostname or ""
    except ValueError:
        return ""
    return host.rstrip(".").lower()


def is_local_zone(host: str, zones: tuple[str, ...] = DEFAULT_LOCAL_ZONES) -> bool:
    host = host.rstrip(".").lower()
    return any(host == z or host.endswith("." + z) for z in zones)


def is_internal_host(host: str) -> bool:
    """localhost, частные/служебные IP и однословные имена (имена контейнеров docker)."""
    host = host.strip("[]").rstrip(".").lower()
    if not host:
        return True
    if host == "localhost" or host.endswith(".localhost") or host.endswith(".internal") or host.endswith(".local"):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return "." not in host  # postgres, api, worker-pipeline, sandbox …
    return not ip.is_global


def is_tracker_host(host: str) -> bool:
    host = host.lower()
    return any(host == t or host.endswith("." + t) for t in TRACKER_HOSTS)


def validate_target_url(url: str, zones: tuple[str, ...] = DEFAULT_LOCAL_ZONES) -> str:
    """Проверить URL из запроса /render. Возвращает URL без пробелов по краям или бросает UrlError."""
    url = (url or "").strip()
    if not url:
        raise UrlError("Пустой URL")
    if len(url) > MAX_URL_LENGTH:
        raise UrlError(f"URL длиннее {MAX_URL_LENGTH} символов")
    try:
        parts = urlsplit(url)
    except ValueError as exc:
        raise UrlError("Некорректный URL") from exc
    if parts.scheme.lower() not in ALLOWED_SCHEMES:
        raise UrlError("Разрешены только http и https")
    host = host_of(url)
    if not host:
        raise UrlError("В URL нет хоста")
    if parts.username or parts.password:
        raise UrlError("URL с логином/паролем не открываются")
    if not is_local_zone(host, zones) and is_internal_host(host):
        raise UrlError("Внутренние адреса не открываются")
    return url


def decide(
    url: str,
    method: str = "GET",
    *,
    zones: tuple[str, ...] = DEFAULT_LOCAL_ZONES,
    block_trackers: bool = True,
    allow_external: bool = True,
) -> Decision:
    """Решение для одного запроса страницы (перехват ``context.route``)."""
    scheme = url.split(":", 1)[0].lower() if ":" in url else ""
    if scheme in INTERNAL_SCHEMES:
        return Decision(Action.CONTINUE)
    if scheme not in ALLOWED_SCHEMES:
        return Decision(Action.ABORT, "схема запрещена")
    if method.upper() not in SAFE_METHODS:
        return Decision(Action.ABORT, f"метод {method.upper()} запрещён (формы не отправляются)")
    host = host_of(url)
    if is_local_zone(host, zones):
        return Decision(Action.LOCAL)
    if is_internal_host(host):
        return Decision(Action.ABORT, "внутренний адрес")
    if block_trackers and is_tracker_host(host):
        return Decision(Action.ABORT, "счётчик аналитики не загружается")
    if not allow_external:
        return Decision(Action.ABORT, "внешняя сеть отключена")
    return Decision(Action.CONTINUE)
