"""Разрешение ссылок из постов: редиректы (httpx), песочница Playwright (JS-редиректы, скриншот).

Раздел 7.5 ТЗ: «resolve всех href, таймаут 10 с, сохраняем цепочку»; «сначала httpx с follow_redirects; если
лендинг пустой или есть JS-редирект — запрос в sandbox (Playwright: открыть, ждать 10 с, вернуть финальный URL,
HTML, скриншот; без загрузок и форм)». Контракт песочницы — ``sandbox/README.md``.

Песочница вызывается только отсюда, а этот код исполняется только обработчиками graph в ``worker-pipeline``
(раздел 5: «sandbox вызывается по HTTP только из pipeline»). HTTP API graph ссылки не разрешает.

Защита от SSRF (раздел 10, 10-20): ссылки из постов — недоверенные. Не открываем: не-http(s), логин/пароль в
URL, IP из частных/служебных диапазонов (127.0.0.0/8, 10/8, 172.16/12, 192.168/16, 169.254/16, ::1 …),
однословные имена (``postgres``, ``api``, ``localhost``), ``*.localhost/.local/.internal``, нестандартные порты.
Каждый шаг редиректа проверяется заново (event hook httpx). Имя, которое резолвится в частный адрес, тоже
отклоняется (проверка DNS перед запросом).
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import ipaddress
import logging
import re
import socket
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import httpx

from kuzatuv.core.config import get_settings
from kuzatuv.core.security import mask_phones_in_text, redact

from .evidence import domain_of, extract_trackers

log = logging.getLogger(__name__)

#: «таймаут 10 с» (7.5)
RESOLVE_TIMEOUT_SECONDS = 10.0
MAX_REDIRECTS = 10
MAX_BODY_BYTES = 2_000_000
#: песочница ждёт до 10 с, её жёсткий таймаут 30 с → клиенту ≥ 35 с (sandbox/README.md)
SANDBOX_TIMEOUT_SECONDS = 40.0
SANDBOX_WAIT_SECONDS = 10
ALLOWED_PORTS = frozenset({None, 80, 443, 8080, 8443})
BLOCKED_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home.arpa", ".intranet", ".corp")
#: видимого текста меньше — лендинг «пустой» (заглушка, всё рисует JS)
EMPTY_TEXT_CHARS = 40
USER_AGENT = "Mozilla/5.0 (compatible; KuzatuvBot/0.1; +public-ads-monitoring)"

#: JS-редирект или meta refresh в HTML
JS_REDIRECT_RE = re.compile(
    r"(?:window|document|top|self|parent)?\.?location(?:\.href)?\s*=(?!=)"
    r"|location\.(?:replace|assign)\s*\("
    r"|<meta[^>]+http-equiv\s*=\s*[\"']?refresh",
    re.IGNORECASE,
)
_TAG_RE = re.compile(r"<(script|style|noscript|template)\b.*?</\1\s*>|<[^>]+>", re.IGNORECASE | re.DOTALL)


class UnsafeURLError(ValueError):
    """URL ведёт во внутреннюю сеть или недопустим (SSRF)."""


@dataclass
class PageSnapshot:
    url: str
    html: str


@dataclass
class Resolution:
    """Итог разрешения одной ссылки."""

    url: str
    final_url: str | None = None
    redirect_chain: list[str] = field(default_factory=list)
    #: домен страницы -> трекеры из её HTML
    trackers: dict[str, list[str]] = field(default_factory=dict)
    via: str = "error"  # httpx / sandbox / error / skipped
    http_status: int | None = None
    screenshot_png: bytes | None = None
    error: str | None = None

    @property
    def final_domain(self) -> str | None:
        return domain_of(self.final_url) if self.final_url else None

    @property
    def responded(self) -> bool:
        """Сайт ответил (страница получена) — нужно для статуса ``blocked_but_active``."""
        return self.via in {"httpx", "sandbox"} and self.http_status is not None and self.http_status < 400


# --------------------------------------------------------------------------- SSRF


def _is_private_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return bool(
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or (isinstance(ip, ipaddress.IPv4Address) and ip in ipaddress.ip_network("100.64.0.0/10"))
    )


def check_url_safe(url: str) -> str:
    """Проверить URL до запроса; вернуть хост. ``UnsafeURLError`` — не открывать."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError as exc:
        raise UnsafeURLError("Некорректный URL") from exc
    if parts.scheme.lower() not in {"http", "https"}:
        raise UnsafeURLError("Разрешены только ссылки http(s)")
    if parts.username or parts.password:
        raise UnsafeURLError("Ссылка с логином/паролем не открывается")
    host = (parts.hostname or "").rstrip(".").lower()
    if not host:
        raise UnsafeURLError("В ссылке нет хоста")
    if port not in ALLOWED_PORTS:
        raise UnsafeURLError("Нестандартный порт не открывается")
    try:
        ip = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        ip = None
    if ip is not None:
        if _is_private_ip(ip):
            raise UnsafeURLError("Внутренний адрес не открывается")
        return host
    if "." not in host or host == "localhost" or host.endswith(BLOCKED_SUFFIXES):
        raise UnsafeURLError("Внутреннее имя хоста не открывается")
    return host


async def resolves_to_private(host: str) -> bool:
    """Имя резолвится в частный/служебный адрес. Ошибка DNS — ``False`` (запрос и так не пройдёт)."""
    try:
        ipaddress.ip_address(host.strip("[]"))
        return False  # IP уже проверен в check_url_safe
    except ValueError:
        pass
    loop = asyncio.get_running_loop()
    try:
        infos = await asyncio.wait_for(loop.getaddrinfo(host, None, type=socket.SOCK_STREAM), timeout=3.0)
    except (TimeoutError, OSError):
        return False
    for info in infos:
        try:
            if _is_private_ip(ipaddress.ip_address(info[4][0])):
                return True
        except ValueError:
            continue
    return False


async def ensure_safe(url: str) -> None:
    host = check_url_safe(url)
    if await resolves_to_private(host):
        raise UnsafeURLError("Имя хоста указывает во внутреннюю сеть")


# --------------------------------------------------------------------------- HTML


def visible_text(html: str) -> str:
    return re.sub(r"\s+", " ", _TAG_RE.sub(" ", html or "")).strip()


def has_js_redirect(html: str) -> bool:
    return bool(JS_REDIRECT_RE.search(html or ""))


def needs_sandbox(html: str | None) -> bool:
    """Лендинг пустой или с JS-редиректом/meta refresh → нужна песочница."""
    if not html or not html.strip():
        return True
    return has_js_redirect(html) or len(visible_text(html)) < EMPTY_TEXT_CHARS


def _safe(url: str) -> str:
    """URL для хранения/логов: телефоны в пути/параметрах замаскированы."""
    return mask_phones_in_text(url)


def _add_trackers(res: Resolution, page_url: str | None, html: str | None) -> None:
    if not page_url or not html:
        return
    found = extract_trackers(html)
    if not found:
        return
    domain = domain_of(page_url)
    if not domain:
        return
    merged = set(res.trackers.get(domain, [])) | found
    res.trackers[domain] = sorted(merged)


# --------------------------------------------------------------------------- httpx


async def fetch_with_httpx(url: str, *, client: httpx.AsyncClient | None = None) -> tuple[Resolution, str | None]:
    """GET с ``follow_redirects`` и таймаутом 10 с; каждый шаг редиректа проверяется на SSRF."""
    res = Resolution(url=_safe(url))
    await ensure_safe(url)

    async def _guard(request: httpx.Request) -> None:
        await ensure_safe(str(request.url))

    own = client is None
    http = client or httpx.AsyncClient(
        follow_redirects=True,
        max_redirects=MAX_REDIRECTS,
        timeout=httpx.Timeout(RESOLVE_TIMEOUT_SECONDS),
        headers={"User-Agent": USER_AGENT, "Accept": "text/html,*/*;q=0.5"},
        event_hooks={"request": [_guard]},
    )
    html: str | None = None
    try:
        async with http.stream("GET", url) as resp:
            chain = [str(r.url) for r in resp.history] + [str(resp.url)]
            res.redirect_chain = [_safe(u) for u in chain]
            res.final_url = _safe(str(resp.url))
            res.http_status = resp.status_code
            ctype = resp.headers.get("content-type", "").lower()
            if not ctype or "html" in ctype or ctype.startswith("text/"):
                body = bytearray()
                async for chunk in resp.aiter_bytes():
                    body.extend(chunk)
                    if len(body) >= MAX_BODY_BYTES:
                        break
                html = bytes(body[:MAX_BODY_BYTES]).decode(resp.encoding or "utf-8", errors="replace")
        res.via = "httpx"
        _add_trackers(res, str(resp.url), html)
    finally:
        if own:
            await http.aclose()
    return res, html


# --------------------------------------------------------------------------- sandbox


async def render_in_sandbox(url: str, *, client: httpx.AsyncClient | None = None) -> dict:
    """``POST {SANDBOX_URL}/render`` (контракт sandbox/README.md). Ошибка → ``httpx.HTTPError``/``ValueError``."""
    base = get_settings().sandbox_url.rstrip("/")
    own = client is None
    http = client or httpx.AsyncClient(timeout=httpx.Timeout(SANDBOX_TIMEOUT_SECONDS))
    try:
        resp = await http.post(f"{base}/render", json={"url": url, "wait_seconds": SANDBOX_WAIT_SECONDS})
        if resp.status_code != 200:
            detail = ""
            try:
                detail = str(resp.json().get("detail", ""))
            except ValueError:
                pass
            raise ValueError(f"песочница ответила {resp.status_code}: {detail}".strip())
        data = resp.json()
        if not isinstance(data, dict):
            raise ValueError("песочница вернула не объект")
        return data
    finally:
        if own:
            await http.aclose()


def _merge_chain(first: list[str], second: list[str]) -> list[str]:
    out: list[str] = []
    for url in [*first, *second]:
        if not out or out[-1] != url:
            out.append(url)
    return out


async def resolve_url(url: str, *, use_sandbox: bool = True) -> Resolution:
    """Разрешить ссылку: httpx → (пусто / JS-редирект / ошибка сети) → песочница.

    Никогда не бросает исключений: ошибка записывается в ``Resolution.error`` (через ``redact``).
    """
    try:
        check_url_safe(url)
    except UnsafeURLError as exc:
        return Resolution(url=_safe(url), via="skipped", error=str(exc))

    res: Resolution
    html: str | None = None
    try:
        res, html = await fetch_with_httpx(url)
    except UnsafeURLError as exc:
        return Resolution(url=_safe(url), via="skipped", error=str(exc))
    except (httpx.HTTPError, UnicodeError, ValueError) as exc:
        # DNS/соединение/таймаут: лендинг не получен — считаем «пустым» и пробуем песочницу
        res = Resolution(url=_safe(url), via="error", error=redact(f"{type(exc).__name__}: {exc}")[:500])

    if not use_sandbox or (res.via == "httpx" and not needs_sandbox(html)):
        return res

    target = res.final_url if res.via == "httpx" and res.final_url else url
    try:
        await ensure_safe(target)
        data = await render_in_sandbox(target)
    except UnsafeURLError as exc:
        res.error = str(exc)
        return res
    except (httpx.HTTPError, ValueError) as exc:
        message = redact(f"песочница: {type(exc).__name__}: {exc}")[:500]
        res.error = f"{res.error}; {message}" if res.error else message
        log.info("Песочница не открыла %s: %s", _safe(target), message)
        return res

    final_url = str(data.get("final_url") or target)
    try:
        check_url_safe(final_url)
    except UnsafeURLError as exc:
        res.error = f"песочница: {exc}"
        return res
    sandbox_chain = [str(u) for u in data.get("redirect_chain") or [] if isinstance(u, str)]
    res.redirect_chain = _merge_chain(res.redirect_chain or [_safe(url)], [_safe(u) for u in sandbox_chain])
    if not res.redirect_chain or res.redirect_chain[-1] != _safe(final_url):
        res.redirect_chain = _merge_chain(res.redirect_chain, [_safe(final_url)])
    res.final_url = _safe(final_url)
    status = data.get("status")
    res.http_status = int(status) if isinstance(status, int) else 200
    res.via = "sandbox"
    res.error = None
    _add_trackers(res, final_url, data.get("html") if isinstance(data.get("html"), str) else None)
    shot = data.get("screenshot_png_b64")
    if isinstance(shot, str) and shot:
        try:
            res.screenshot_png = base64.b64decode(shot, validate=True)
        except (binascii.Error, ValueError):
            res.screenshot_png = None
    return res
