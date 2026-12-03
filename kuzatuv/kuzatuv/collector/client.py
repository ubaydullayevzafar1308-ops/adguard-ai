"""HTTP-клиент краулера публичных страниц Telegram (раздел 7.1, п. 1–2, 6 ТЗ).

* Ходит только на ``https://t.me/s/<username>`` (+ ``?before=<id>``) и ``https://t.me/<username>/<id>?embed=1``,
  без авторизации: нет логина, заголовков ``Authorization``, cookies не сохраняются и не отправляются.
* Общий лимит ``TME_MAX_RPM`` запросов в минуту на все запросы к t.me (лента, история, embed) — скользящее окно.
* Перед каждым запросом к t.me — случайная задержка 0–3 с.
* Ответ 429 → пауза 60 → 120 → 300 с (дальше 300), уровень паузы общий для клиента и сбрасывается после
  первого успешного ответа.
* Картинки поста качаются только с CDN Telegram (``*.telesco.pe``, ``*.cdn-telegram.org``, ``telegram.org``),
  с отдельным лимитом ``IMAGE_MAX_RPM`` и ограничением размера.
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
from collections import deque
from collections.abc import Awaitable, Callable
from http.cookiejar import CookieJar, CookiePolicy
from urllib.parse import urlparse

import httpx

from .parser import USERNAME_RE

log = logging.getLogger(__name__)

TME_BASE = "https://t.me"
USER_AGENT = "Mozilla/5.0 (compatible; KuzatuvMVP/0.1; public t.me/s preview reader)"
BACKOFF_429: tuple[float, ...] = (60.0, 120.0, 300.0)
#: Сколько раз подряд повторять запрос после 429, прежде чем сдаться (паузы 60, 120, 300, 300).
MAX_429_RETRIES = 4
JITTER_MAX_SECONDS = 3.0
MAX_TRANSPORT_RETRIES = 1
TRANSPORT_RETRY_PAUSE = 5.0
#: Лимит на скачивание картинок с CDN (это не t.me, поэтому не входит в TME_MAX_RPM).
# TODO(вопрос): считать ли запросы к CDN картинок в TME_MAX_RPM? Сейчас — отдельный лимит.
IMAGE_MAX_RPM = 120
MAX_IMAGE_BYTES = 10 * 1024 * 1024
#: Хосты CDN Telegram для картинок. ``t.me`` здесь намеренно НЕТ: любой запрос к t.me обязан идти через
#: ``_get_tme`` (общий TME_MAX_RPM, задержка 0–3 с, паузы на 429), а не через отдельный лимит картинок.
IMAGE_HOST_SUFFIXES = ("telesco.pe", "cdn-telegram.org", "telegram.org")
TIMEOUT = httpx.Timeout(20.0, connect=10.0)

SleepFunc = Callable[[float], Awaitable[None]]


class StopRequested(Exception):  # noqa: N818 - это не ошибка, а сигнал остановки
    """Получен сигнал остановки процесса во время ожидания."""


class TmeRateLimitedError(Exception):
    """t.me продолжает отвечать 429 после всех пауз."""


class TmeHTTPError(Exception):
    def __init__(self, status: int, url: str) -> None:
        super().__init__(f"t.me ответил {status} на {url}")
        self.status = status
        self.url = url


class _RejectAllCookies(CookiePolicy):
    """Политика cookies «ничего не принимать и ничего не отправлять»."""

    netscape = True
    rfc2965 = False
    hide_cookie2 = True

    def set_ok(self, cookie: object, request: object) -> bool:
        return False

    def return_ok(self, cookie: object, request: object) -> bool:
        return False

    def domain_return_ok(self, domain: str, request: object) -> bool:
        return False

    def path_return_ok(self, path: str, request: object) -> bool:
        return False


def _no_cookies() -> CookieJar:
    """Банка cookies, которая ничего не принимает: краулер не хранит и не шлёт cookies.

    Передаётся в httpx именно ``CookieJar`` (``httpx.Cookies`` скопировал бы cookies в обычную банку).
    """
    return CookieJar(policy=_RejectAllCookies())


class RateLimiter:
    """Не больше ``rpm`` запросов за любые 60 секунд (скользящее окно)."""

    def __init__(self, rpm: int, *, clock: Callable[[], float] = time.monotonic, sleep: SleepFunc) -> None:
        if rpm < 1:
            raise ValueError("Лимит запросов в минуту должен быть ≥ 1")
        self.rpm = rpm
        self.window = 60.0
        self._clock = clock
        self._sleep = sleep
        self._stamps: deque[float] = deque()

    async def acquire(self) -> None:
        while True:
            now = self._clock()
            while self._stamps and now - self._stamps[0] >= self.window:
                self._stamps.popleft()
            if len(self._stamps) < self.rpm:
                self._stamps.append(now)
                return
            await self._sleep(self.window - (now - self._stamps[0]) + 0.01)


class TmeClient:
    """Асинхронный клиент t.me с лимитами. Использовать как ``async with TmeClient(...) as c``."""

    def __init__(
        self,
        *,
        max_rpm: int = 20,
        image_max_rpm: int = IMAGE_MAX_RPM,
        stop: asyncio.Event | None = None,
        sleep: SleepFunc | None = None,
        clock: Callable[[], float] = time.monotonic,
        jitter: Callable[[float, float], float] = random.uniform,
        http: httpx.AsyncClient | None = None,
        backoff: tuple[float, ...] = BACKOFF_429,
        max_429_retries: int = MAX_429_RETRIES,
    ) -> None:
        self.stop = stop
        self._sleep_impl = sleep
        self._jitter = jitter
        self.backoff = backoff
        self.max_429_retries = max_429_retries
        self._backoff_level = 0
        self.limiter = RateLimiter(max_rpm, clock=clock, sleep=self.sleep)
        self.image_limiter = RateLimiter(image_max_rpm, clock=clock, sleep=self.sleep)
        self._own_http = http is None
        self.http = http or httpx.AsyncClient(
            headers={"User-Agent": USER_AGENT, "Accept-Language": "en-US,en;q=0.8"},
            timeout=TIMEOUT,
            follow_redirects=True,
            cookies=_no_cookies(),
        )
        self.requests_made = 0
        self._lock = asyncio.Lock()

    async def __aenter__(self) -> TmeClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._own_http:
            await self.http.aclose()

    # --- ожидание с учётом сигнала остановки ------------------------------------------------------------------
    async def sleep(self, seconds: float) -> None:
        if seconds <= 0:
            return
        if self._sleep_impl is not None:
            await self._sleep_impl(seconds)
        elif self.stop is None:
            await asyncio.sleep(seconds)
        else:
            try:
                await asyncio.wait_for(self.stop.wait(), timeout=seconds)
            except TimeoutError:
                return
        if self.stop is not None and self.stop.is_set():
            raise StopRequested

    def _check_stop(self) -> None:
        if self.stop is not None and self.stop.is_set():
            raise StopRequested

    # --- запрос к t.me ----------------------------------------------------------------------------------------
    async def _get_tme(self, url: str, params: dict[str, str] | None = None) -> httpx.Response:
        async with self._lock:
            retries = 0
            transport_retries = 0
            while True:
                self._check_stop()
                await self.limiter.acquire()
                await self.sleep(self._jitter(0.0, JITTER_MAX_SECONDS))
                self.requests_made += 1
                self.http.cookies.clear()
                try:
                    resp = await self.http.get(url, params=params)
                except httpx.TransportError:
                    # обрыв соединения/таймаут: один повтор через паузу, затем ошибка уходит вызывающему
                    if transport_retries >= MAX_TRANSPORT_RETRIES:
                        raise
                    transport_retries += 1
                    log.warning("Сетевая ошибка запроса к t.me, повтор через %d с", int(TRANSPORT_RETRY_PAUSE))
                    await self.sleep(TRANSPORT_RETRY_PAUSE)
                    continue
                if resp.status_code == 429:
                    if retries >= self.max_429_retries:
                        raise TmeRateLimitedError(f"t.me отвечает 429 после {retries} пауз: {url}")
                    pause = self.backoff[min(self._backoff_level, len(self.backoff) - 1)]
                    retry_after = resp.headers.get("Retry-After")
                    if retry_after and retry_after.isdigit():
                        pause = max(pause, float(retry_after))
                    log.warning("t.me ответил 429, пауза %d с", int(pause))
                    self._backoff_level += 1
                    retries += 1
                    await self.sleep(pause)
                    continue
                self._backoff_level = 0  # сброс эскалации после успешного (не 429) ответа
                return resp

    @staticmethod
    def _check_username(username: str) -> str:
        name = username.lstrip("@")
        if not USERNAME_RE.match(name):
            raise ValueError(f"Некорректный username: {username!r}")
        return name

    async def fetch_channel_page(self, username: str, before: int | None = None) -> str:
        """``GET https://t.me/s/<username>`` (история — ``?before=<message_id>``). Возвращает HTML."""
        name = self._check_username(username)
        params = {"before": str(int(before))} if before is not None else None
        url = f"{TME_BASE}/s/{name}"
        resp = await self._get_tme(url, params)
        if resp.status_code >= 400:
            raise TmeHTTPError(resp.status_code, str(resp.request.url))
        return resp.text

    async def fetch_embed(self, username: str, message_id: int) -> str:
        """``GET https://t.me/<username>/<id>?embed=1`` — перепроверка поста. Возвращает HTML."""
        name = self._check_username(username)
        url = f"{TME_BASE}/{name}/{int(message_id)}"
        resp = await self._get_tme(url, {"embed": "1"})
        if resp.status_code >= 400:
            raise TmeHTTPError(resp.status_code, str(resp.request.url))
        return resp.text

    # --- картинки ---------------------------------------------------------------------------------------------
    @staticmethod
    def image_url_allowed(url: str) -> bool:
        try:
            parsed = urlparse(url)
        except ValueError:
            return False
        host = (parsed.hostname or "").lower()
        return parsed.scheme == "https" and any(host == s or host.endswith("." + s) for s in IMAGE_HOST_SUFFIXES)

    async def fetch_image(self, url: str) -> bytes | None:
        """Скачать картинку поста с CDN Telegram (другие хосты не трогаем). ``None`` — не удалось."""
        if not self.image_url_allowed(url):
            log.info("Картинка с неразрешённого хоста пропущена")
            return None
        self._check_stop()
        await self.image_limiter.acquire()
        self.http.cookies.clear()
        try:
            async with self.http.stream("GET", url) as resp:
                if resp.status_code != 200:
                    return None
                chunks: list[bytes] = []
                size = 0
                async for chunk in resp.aiter_bytes():
                    size += len(chunk)
                    if size > MAX_IMAGE_BYTES:
                        return None
                    chunks.append(chunk)
                return b"".join(chunks)
        except httpx.HTTPError:
            log.warning("Ошибка скачивания картинки поста", exc_info=True)
            return None
