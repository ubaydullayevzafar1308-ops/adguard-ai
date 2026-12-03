# Песочница Kuzatuv (Playwright, этап M8)

Отдельный сервис-контейнер (`sandbox` в docker-compose): открывает лендинг в headless Chromium, ждёт до 10 с,
возвращает финальный URL, HTML, скриншот и цепочку переходов. Нужна graph для JS-редиректов, meta refresh и
пустых лендингов (раздел 7.5 ТЗ). Вызывается **только из worker-pipeline** по `SANDBOX_URL`
(`http://sandbox:8100`); порт 8100 только внутренний, сеть `sandbox` без доступа к `postgres`.

```text
sandbox/
  Dockerfile              # mcr.microsoft.com/playwright/python:v1.55.0-noble + FastAPI/Uvicorn, USER pwuser
  requirements.txt        # fastapi, pydantic, uvicorn (Playwright и Chromium — из базового образа)
  sandbox_service/
    server.py             # HTTP API (FastAPI), жёсткий таймаут 30 с
    renderer.py           # Playwright: контекст без загрузок/форм, перехват запросов, ожидание, скриншот
    policy.py             # какие URL открывать, что делать с каждым запросом страницы
    landings.py           # статика синтетических лендингов *.example
  landings/<домен>/…      # генерирует data/synthetic/make_synthetic.py
```

## HTTP-контракт (для клиента graph)

### `GET /health`

`200 {"status": "ok", "browser": "ready", "error": null, "landings": 27, "hard_timeout_seconds": 30}`;
`503` со `status: "degraded"`, если Chromium не запустился.

### `POST /render`

Запрос (`application/json`):

| Поле | Тип | По умолчанию | Смысл |
|---|---|---|---|
| `url` | string ≤ 2048 | — | только `http`/`https`; без логина/пароля; внутренние адреса (localhost, частные IP, однословные имена `postgres`, `api`…) запрещены |
| `wait_seconds` | number 0..10 | 10 | ждать до N секунд после открытия |
| `idle_seconds` | number 0..10 | 10 | по умолчанию ждать ровно `wait_seconds` (раздел 7.5: «открыть, ждать 10 с» — отложенный JS-редирект тоже ловится); явно переданное меньшее значение — досрочно закончить, если страница загружена и N секунд не было переходов главного фрейма |

Ответ `200`:

```json
{
  "url": "https://go.fastprofit.example/?utm_source=syn_kripto_uz&aff=syn101",
  "final_url": "https://fastprofit.example/start/",
  "status": 200,
  "title": "FastProfit — kafolatlangan daromad",
  "html": "<!DOCTYPE html>…ym(97340218, \"init\", …)…",
  "html_truncated": false,
  "screenshot_png_b64": "iVBORw0KGgo…",
  "redirect_chain": ["https://go.fastprofit.example/?utm_source=…", "https://fastprofit.example/start/"],
  "blocked": [{"url": "https://mc.yandex.ru/metrika/tag.js", "reason": "счётчик аналитики не загружается"}],
  "downloads_blocked": [],
  "elapsed_ms": 3412
}
```

* `final_url` — адрес главного фрейма после всех редиректов (HTTP 3xx, `location.href`, meta refresh);
* `redirect_chain` — все навигационные запросы главного фрейма по порядку (первый — исходный `url`,
  последний — `final_url`);
* `html` — `page.content()` финальной страницы (DOM после скриптов), обрезается до 2 000 000 символов
  (`html_truncated`); трекеры (Метрика/GA/FB Pixel) ищите в нём регулярками 7.5;
* `screenshot_png_b64` — PNG 1280×800 (видимая область), base64; graph кладёт байты в BlobStore и пишет
  sha256 в `domains.screenshot_sha256`. Пустая строка, если скриншот снять не удалось;
* `blocked` — заблокированные запросы страницы (формы/POST, счётчики аналитики, внутренние адреса);
* `downloads_blocked` — URL, попытки скачать которые отменены (в т.ч. если сам `url` — файл).

Ошибки (тело `{"detail": "<текст на русском>"}`):

| Код | Когда |
|---|---|
| 422 | недопустимый URL или параметры (`wait_seconds > 10` и т.п.) |
| 502 | страницу не удалось открыть (DNS, отказ соединения, TLS…) |
| 504 | превышен общий таймаут 30 с (зависшая страница) |
| 500 | внутренняя ошибка песочницы |

Рекомендации клиенту (graph): httpx-таймаут чтения ≥ 35 с; 502/504 — сохранить домен без скриншота и
попробовать при следующей проверке; не передавать в песочницу токены и cookie.

### `GET /landings`, `GET /landings/{host}/{path}`

Список хостов синтетики и раздача файла лендинга (для `curl` внутри сети `sandbox`/из контейнера):

```bash
docker compose exec sandbox python -c "import urllib.request as u; print(u.urlopen('http://localhost:8100/landings/go.fastprofit.example/').read().decode())"
```

## Ограничения (раздел 10 ТЗ)

* **Без загрузок:** контекст с `accept_downloads=False`, событие `download` отменяется, не-HTML ответы
  синтетики отдаются с `Content-Disposition: attachment`.
* **Без форм:** песочница ничего не кликает и не заполняет; скрипт инициализации подменяет
  `HTMLFormElement.prototype.submit/requestSubmit` и гасит событие `submit`; все запросы, кроме
  `GET/HEAD/OPTIONS`, блокируются (`blocked`).
* **Таймаут:** общий жёсткий 30 с на запрос (`asyncio.wait_for`), навигация ≤ 15 с, ожидание ≤ 10 с.
* Всплывающие окна закрываются, `alert/confirm` отклоняются, service worker'ы запрещены, каждый рендер —
  новый контекст браузера (без cookie и кэша между запросами); процесс — пользователь `pwuser`.
* Синтетическая зона `*.example` обслуживается локально (перехват `context.route`, без DNS). Счётчики
  аналитики не загружаются (`SANDBOX_BLOCK_TRACKERS=1`): трекеры видны в HTML, исполнять их не нужно.

Переменные окружения: `SANDBOX_HARD_TIMEOUT` (≤ 30, по умолчанию 30), `SANDBOX_BLOCK_TRACKERS` (1),
`SANDBOX_ALLOW_EXTERNAL` (1 — реальные сайты из ссылок постов; 0 — только синтетика), `SANDBOX_MAX_CONCURRENCY` (2),
`SANDBOX_LANDINGS_DIR` (`/srv/landings`), `LOG_LEVEL`.

## Тесты

* `tests/sandbox` без браузера: политика, статика, HTTP API с фейковым рендером (таймаут, ошибки), логика
  рендера на фейковых объектах Playwright (загрузки, формы, цепочка переходов, ожидание).
* `tests/sandbox/test_live.py` (маркер `integration`): настоящий Chromium через запущенный контейнер:

  ```bash
  docker run -d --rm --name kuzatuv-sandbox-test -p 127.0.0.1:18100:8100 kuzatuv-sandbox:latest
  KUZATUV_SANDBOX_LIVE_URL=http://127.0.0.1:18100 .venv/bin/pytest tests/sandbox -m integration -q
  docker stop kuzatuv-sandbox-test
  ```
