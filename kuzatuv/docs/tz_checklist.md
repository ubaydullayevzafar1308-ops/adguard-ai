# Kuzatuv — атомарный чек-лист требований ТЗ

Источник: `Kuzatuv_TZ_MVP.md` v1.0 (3 декабря 2026). Составил контролёр (Fable 5.2). Код этим файлом не меняется.

## Как читать

- **ID** — `<раздел ТЗ>-<номер>`; раздел ТЗ зашит в ID (`7.1-05` = раздел 7.1). ID стабильны: новые пункты только дописываются в конец раздела.
- **Owner** — строго из таблицы владения путями (core, integration, collector, knowledge, inference, synthetic_sandbox, classificator, smart_search, graph, cases, integrator, frontend).
- **Этап** — M0..M12 по разделу 13 ТЗ; `FIN` — сквозные требования, проверяемые на финале (и на каждом раунде аудита).
- **Как проверить** — команда, тест или файл. Сокращения:
  - `схема` — после `make migrate`: `psql -c '\d+ <schema>.<table>'` и сверка с `kuzatuv/<module>/models.py` и миграцией;
  - `pytest <путь>` — должен существовать содержательный тест (с assert по сути требования), и он зелёный;
  - `curl` — запрос к поднятому API (`make up`) с `Authorization: Bearer $API_TOKEN_INSPECTOR|ADMIN`;
  - `grep` — поиск по `kuzatuv/ sandbox/ frontend/ scripts/ tests/`.
- Пункт считается **done**, только если есть реальная логика (не заглушка / `pass` / `NotImplementedError` / TODO вместо кода) и проверка пройдена прогоном. Тест, который ничего не проверяет, = пробел.
- `H` в колонке «Этап» рядом с этапом — пункт объективно требует человека; проверяется наличие инструментов.

---

## Раздел 0. Правила работы

| ID | Требование | Owner | Этап | Как проверить |
|---|---|---|---|---|
| 0-01 | Работа идёт по этапам раздела 13 по порядку; следующий этап не начат, пока не выполнены критерии приёмки текущего | integration | FIN | `CHANGELOG.md` + `docs/progress.md`: порядок записей M0→M12, критерии этапов 13-xx закрыты |
| 0-02 | Каждый модуль — отдельная папка в `kuzatuv/` (collector, smart_search, knowledge, classificator, graph, cases, integrator, inference) | integration | M0 | `ls kuzatuv/` |
| 0-03 | Модуль не импортирует `models.py` другого модуля | integration | FIN | `grep -rnE "from kuzatuv\.(\w+)\.models\|import kuzatuv\.\w+\.models" kuzatuv/` — каждое совпадение только внутри своей папки; желательно тест-страж в `tests/integration/` |
| 0-04 | Данные соседа — только через его `service.py` или событие (нет прямого SQL/ORM в чужую схему, нет импорта чужих `handlers`/внутренностей) | integration | FIN | `grep -rnE "(collector\|smart_search\|knowledge\|classificator\|graph\|cases)\.\w+" kuzatuv/*/` на сырой SQL с чужой схемой; импорты чужих модулей — только `.service` |
| 0-05 | Нет зависимостей вне раздела 3 без явной причины (причина записана в комментарии коммита / changelog) | integration | FIN | `pyproject.toml` dependencies vs раздел 3; лишние — с обоснованием в `CHANGELOG.md`/`changelog.d/` |
| 0-06 | Запрещено: LLM, вызовы внешних AI API, ключи OpenAI/Anthropic/Google и подобные | integration | FIN | `grep -rniE "openai\|anthropic\|gemini\|google\.generativeai\|langchain\|llama\|ollama\|mistral\|cohere\|huggingface_hub.*inference\|chat\.completions\|_API_KEY" .` (кроме ТЗ/docs) — пусто; `pyproject.toml`, `.env.example` |
| 0-07 | Запрещено: вход в аккаунты Telegram или Instagram (нет telethon/pyrogram/tdlib/instaloader/instagrapi, `api_id`, `api_hash`, session-файлов, cookies авторизации) | collector | FIN | `grep -rniE "telethon\|pyrogram\|tdlib\|instaloader\|instagrapi\|api_hash\|api_id\|\.session" .` — пусто |
| 0-08 | Запрещено: сбор адресов, локаций, паспортных данных людей (нет регулярок/полей/таблиц под адрес, гео, ФИО, паспорт, ПИНФЛ) | graph | FIN | `grep -rniE "passport\|паспорт\|pinfl\|пинфл\|address\|адрес\|latitude\|geo\|fio\|фио" kuzatuv/` — нет извлечения/хранения; схемы БД |
| 0-09 | Все тексты интерфейса — на русском | frontend | M6 | открыть `frontend/index.html`: подписи вкладок, кнопок, ошибок, пустых состояний — русские |
| 0-10 | Данные хранятся и показываются как есть (узбекская латиница/кириллица, русский); нормализация не затирает оригинал | collector | M1 | `posts.text_raw` = исходный текст; тест на пост с кириллицей/латиницей |
| 0-11 | После каждого этапа `make test` зелёный | integration | FIN | `make test` → exit 0 (pytest + ruff + pip-audit) |
| 0-12 | После каждого этапа `docker compose up` поднимается с нуля (чистые тома, без ручных шагов кроме `.env`) | integration | FIN | `docker compose down -v && cp .env.example .env && docker compose up -d --build && docker compose ps` — все сервисы running/healthy; `curl :8000/health` = 200 |
| 0-13 | После каждого этапа короткая запись в `CHANGELOG.md` — есть записи по каждому из M0..M12 | integration | FIN | `grep -nE "M(0\|1\|2\|3\|4\|5\|6\|7\|8\|9\|10\|11\|12)\b" CHANGELOG.md` — 13 этапов |
| 0-14 | Неясные требования: выбран простой вариант и оставлен `# TODO(вопрос):`; TODO не подменяют обязательную логику | integration | FIN | `grep -rn "TODO" kuzatuv/ sandbox/ frontend/` — каждое TODO в формате `TODO(вопрос):` и не на месте требуемой логики |

## Раздел 1. Цель и рамки MVP

| ID | Требование | Owner | Этап | Как проверить |
|---|---|---|---|---|
| 1-01 | Демо п.1: очередь инспектора показывает пост с высоким баллом и списком сработавших признаков | frontend | M6 | `make demo`, открыть фронт, вкладка «Очередь»; `curl /v1/queue` |
| 1-02 | Демо п.2: «Похожие» — та же кампания в N каналах (по картинке и тексту) | frontend | M7 | вкладка «Похожие»; `curl /v1/creative-groups/{id}` на синтетике возвращает ≥2 каналов |
| 1-03 | Демо п.3: «Профиль сети» — общие улики (ID Метрики, промокод, бот), уверенность, роли узлов | frontend | M6 | вкладка «Профиль сети»; `curl /v1/clusters/{id}` |
| 1-04 | Демо п.4: «Сайты» — зеркало заблокированного домена, выгрузка для запроса на блокировку | frontend | M6 | вкладка «Сайты»; `curl "/v1/domains?status=mirror"`, кнопка выгрузки → `/v1/blocklist/export` |
| 1-05 | Демо п.5: карточка нарушения — подсвеченный фрагмент + цитата статьи закона + кнопки «Подтвердить / Отклонить» + скачивание пакета доказательств | frontend | M6 | карточка дела во фронте; `curl /v1/cases/{id}` |
| 1-06 | Весь сценарий демо проходится за 3 минуты на синтетике без ручных правок БД | integration | FIN | `make demo` + ручной прогон сценария; `tests/integration` e2e |
| 1-07 | Источники: только публичные Telegram-каналы через `t.me/s/<channel>` и сайты из ссылок в постах | collector | M1 | `grep -rn "t.me" kuzatuv/collector/`; нет других источников |
| 1-08 | Присутствуют все модули MVP: collector, smart_search, knowledge, classificator (скоринг), graph, cases, integrator (импорт/экспорт CSV/XLSX), inference (CPU) | integration | FIN | `ls kuzatuv/`; роутеры подключены в `kuzatuv/api/main.py` |
| 1-09 | Один Postgres, своя схема на модуль (core, collector, smart_search, knowledge, classificator, graph, cases; integrator — при наличии таблиц) | core | M0 | `psql -c '\dn'` после `make migrate` |
| 1-10 | Файлы — локальный диск за интерфейсом `BlobStore` (MinIO опционально) | core | M0 | `kuzatuv/core/blob.py`: `LocalBlobStore`; модули используют порт, не `open()` напрямую |
| 1-11 | Аутентификация: один статический токен на роль (без Keycloak) | core | M0 | `kuzatuv/core/security.py`; `curl` без токена → 401 |
| 1-12 | Вне MVP не реализовано: LLM и RAG с генерацией | integration | FIN | см. 0-06 |
| 1-13 | Вне MVP не реализовано: Instagram | integration | FIN | `grep -rni instagram kuzatuv/ sandbox/` — пусто |
| 1-14 | Вне MVP не реализовано: Keycloak/OneID/E-IMZO/МИП | integration | FIN | `grep -rniE "keycloak\|oneid\|e-?imzo" kuzatuv/ docker-compose.yml` — пусто |
| 1-15 | Вне MVP не реализовано: Kubernetes, RabbitMQ (используется outbox в Postgres), MLflow | integration | FIN | `grep -rniE "rabbit\|pika\|celery\|kafka\|mlflow\|kubernetes" pyproject.toml docker-compose.yml kuzatuv/` — пусто |
| 1-16 | Вне MVP не реализовано: дообучение OCR, графовые нейросети | integration | FIN | `grep -rniE "torch_geometric\|dgl\|finetun" .` — пусто |

## Раздел 2. Принципы

| ID | Требование | Owner | Этап | Как проверить |
|---|---|---|---|---|
| 2-01 | У сигнала нет статуса «нарушение»: `signals.status` ∈ {green, yellow, red} и только | classificator | M3 | `kuzatuv/classificator/models.py`, `grep -rniE "violation\|нарушени" kuzatuv/classificator/` — только в `labels.label` |
| 2-02 | Статус `confirmed` у дела ставится только запросом с ролью `inspector` (никакой обработчик/воркер/админ-токен/сид не ставит `confirmed`) | cases | M5 | `grep -rn "confirmed" kuzatuv/` — единственный путь записи: `POST /v1/cases/{id}/decision` с ролью inspector; `curl` с admin-токеном → 403 |
| 2-03 | В сигнале хранится список признаков с весами | classificator | M3 | `signals.features[*].code, weight`; `pytest tests/classificator` |
| 2-04 | В сигнале хранятся фрагменты (текст, вызвавший признак) | classificator | M3 | `signals.features[*].fragment` непустой для текстовых признаков |
| 2-05 | В сигнале хранится `rule_set_version` | classificator | M3 | схема `classificator.signals` |
| 2-06 | Балл воспроизводим: повторный расчёт того же поста при той же версии набора даёт тот же балл и те же признаки | classificator | M3 | тест детерминизма в `tests/classificator` |
| 2-07 | Краулер ходит только на `t.me/s` (+ `t.me/<u>/<id>?embed=1` для перепроверок) и по ссылкам из постов, без авторизации (нет cookies, логина, заголовков авторизации) | collector | M1 | `grep -rnE "httpx\|Cookie\|auth" kuzatuv/collector/ kuzatuv/workers/collector.py` |
| 2-08 | В графе нет узлов «человек» (тип узла только из списка 7.5) | graph | M4 | CHECK/Enum `graph.nodes.type`; `grep -rniE "person\|human\|человек" kuzatuv/graph/` |
| 2-09 | Телефоны в графе — только HMAC-хеш (узел `phone_hash`, значение = `hash_phone()`) | graph | M4 | `SELECT value FROM graph.nodes WHERE type='phone_hash'` — 64 hex, нет `998…`; тест |
| 2-10 | На экране телефон только маской `+998 90 ***-**-12` | graph | M4 | `curl /v1/clusters/{id}` и `/v1/cases/{id}` на синтетике: `grep -E "998[ -]?\(?[0-9]{2}\)?[ -]?[0-9]{3}"` в ответах — только маска |
| 2-11 | Доказательство собирается в момент сбора: сырой HTML сохраняется сразу с SHA-256 и временем | collector | M1 | `posts.text_html_sha256` + blob существует + `first_seen_at`; тест |
| 2-12 | Доказательство: картинка сохраняется сразу с SHA-256 и временем | collector | M1 | `posts.media` = sha256, blob существует; тест |
| 2-13 | Владение данными: в таблицы пишет только модуль-хозяин (напр. cases пишет `labels` через `classificator.service`; collector-каналы из integrator — через `collector.service`) | integration | FIN | grep INSERT/UPDATE/`session.add` по чужим моделям; см. 0-03, 0-04 |
| 2-14 | Идемпотентность: ключ поста `(channel_id, message_id)` — повторная обработка не создаёт дублей | collector | M1 | UNIQUE в БД + тест повторного опроса |
| 2-15 | Идемпотентность: ключ события `event_id` — повторная доставка события не создаёт дублей ни в одном обработчике (сигналы, узлы/рёбра, дела, группы) | core | M0 | `core.inbox` + тесты повторной доставки в каждом модуле |

## Раздел 3. Стек

| ID | Требование | Owner | Этап | Как проверить |
|---|---|---|---|---|
| 3-01 | Python 3.12 | integration | M0 | `pyproject.toml` `requires-python`, `Dockerfile` базовый образ `python:3.12*` |
| 3-02 | API на FastAPI | integration | M0 | `pyproject.toml`, `kuzatuv/api/main.py` |
| 3-03 | Pydantic v2 | integration | M0 | `uv.lock`/`pip show pydantic` ≥ 2 |
| 3-04 | Uvicorn | integration | M0 | `docker-compose.yml` команда api |
| 3-05 | PostgreSQL 16 + pgvector | integration | M0 | образ `pgvector/pgvector:pg16`; `CREATE EXTENSION vector` в миграции |
| 3-06 | SQLAlchemy 2 (async) | core | M0 | `kuzatuv/core/db.py`: `create_async_engine`, `AsyncSession` |
| 3-07 | Alembic | integration | M0 | `alembic.ini`, `migrations/env.py`, `make migrate` |
| 3-08 | HTTP-клиент httpx | collector | M1 | `grep -rn "import requests\|aiohttp" kuzatuv/` — пусто |
| 3-09 | Парсинг selectolax (не bs4/lxml) | collector | M1 | `grep -rn "selectolax" kuzatuv/collector/`; нет `bs4` |
| 3-10 | Планировщик APScheduler | collector | M1 | `kuzatuv/workers/collector.py` |
| 3-11 | Браузер-песочница Playwright (Chromium) в отдельном контейнере | synthetic_sandbox | M8 | `sandbox/` Dockerfile, `docker-compose.yml` |
| 3-12 | Картинки: Pillow | inference | M7 | `pyproject.toml` |
| 3-13 | Картинки: pdqhash | inference | M7 | `kuzatuv/inference/` импорт `pdqhash` |
| 3-14 | Картинки: open_clip (ViT-B-32, CPU) | inference | M7 | `kuzatuv/inference/` |
| 3-15 | onnxruntime | inference | M9 | `pyproject.toml`; используется для Xattot |
| 3-16 | OCR: Xattot (ONNX, CPU) — основной | inference | M9 | `kuzatuv/inference/`: адаптер Xattot |
| 3-17 | OCR: PaddleOCR — запасной | inference | M9 | адаптер PaddleOCR + выбор при отсутствии Xattot |
| 3-18 | Текст: rapidfuzz (нечёткое совпадение) | classificator | M3 | `grep -rn rapidfuzz kuzatuv/classificator/` |
| 3-19 | Текст: datasketch (MinHash) | inference | M7 | `grep -rn datasketch kuzatuv/inference/` |
| 3-20 | Граф: networkx | graph | M4 | `grep -rn networkx kuzatuv/graph/` |
| 3-21 | Веса: scikit-learn (логистическая регрессия) | classificator | M12 | `kuzatuv/classificator/recalibrate.py` |
| 3-22 | Экспорт: openpyxl | integrator | M11 | `grep -rn openpyxl kuzatuv/` |
| 3-23 | Экспорт: reportlab (PDF-акт) | cases | M5 | `grep -rn reportlab kuzatuv/cases/` |
| 3-24 | Тесты: pytest | integration | M0 | `pyproject.toml` dev-deps, `.venv/bin/pytest -q` |
| 3-25 | Тесты: pytest-asyncio | integration | M0 | `pyproject.toml` |
| 3-26 | Тесты: respx (мок httpx) — сетевые тесты не ходят в интернет | collector | M1 | `grep -rn respx tests/` |
| 3-27 | Качество: ruff | integration | M0 | `.venv/bin/ruff check .` → 0 ошибок |
| 3-28 | Качество: mypy (по возможности) | integration | FIN | конфиг в `pyproject.toml`; `.venv/bin/mypy kuzatuv` (не блокирующее) |
| 3-29 | Запуск: Docker Compose | integration | M0 | `docker-compose.yml` |
| 3-30 | Фронт: `frontend/index.html`; генерация синтетики (`makePosts()`) заменена на `fetch` к API | frontend | M6 | `grep -n "makePosts\|Math.random" frontend/index.html` — нет генерации данных; есть `fetch(` |
| 3-31 | Настройки через pydantic-settings | core | M0 | `kuzatuv/core/config.py` |

## Раздел 4. Структура репозитория

| ID | Требование | Owner | Этап | Как проверить |
|---|---|---|---|---|
| 4-01 | `kuzatuv/core/config.py` — настройки из env (pydantic-settings) | core | M0 | файл + тест чтения env |
| 4-02 | `kuzatuv/core/db.py` — engine, session, схемы | core | M0 | файл |
| 4-03 | `kuzatuv/core/events.py` — CloudEvent, `publish()` → outbox, consumer loop | core | M0 | файл |
| 4-04 | `kuzatuv/core/ports.py` — интерфейсы `BlobStore`, `OCR`, `ImageEmbedder`, `Hasher` | core | M0 | файл: 4 Protocol |
| 4-05 | `kuzatuv/core/blob.py` — `LocalBlobStore` (`MinioBlobStore` опционально) | core | M0 | файл |
| 4-06 | `kuzatuv/core/security.py` — проверка токена, роли, HMAC телефонов | core | M0 | файл |
| 4-07 | `kuzatuv/core/text.py` — нормализация текста, общая для всех модулей (модули не держат свою копию нормализации) | core | M0 | файл; `grep -rn "def normalize" kuzatuv/` — одна реализация |
| 4-08 | collector: `models.py`, `service.py`, `handlers.py`, `api.py` | collector | M1 | `ls kuzatuv/collector/` |
| 4-09 | smart_search: `models.py`, `service.py`, `handlers.py`, `api.py` | smart_search | M7 | `ls kuzatuv/smart_search/` |
| 4-10 | knowledge: `models.py`, `service.py`, `handlers.py` (если есть реакции), `api.py` | knowledge | M2 | `ls kuzatuv/knowledge/` |
| 4-11 | classificator: `models.py`, `service.py`, `handlers.py`, `api.py` (если есть) | classificator | M3 | `ls kuzatuv/classificator/` |
| 4-12 | graph: `models.py`, `service.py`, `handlers.py`, `api.py` | graph | M4 | `ls kuzatuv/graph/` |
| 4-13 | cases: `models.py`, `service.py`, `handlers.py`, `api.py` | cases | M5 | `ls kuzatuv/cases/` |
| 4-14 | integrator: `service.py`, `handlers.py`, `api.py` (`models.py` — если есть таблицы) | integrator | M11 | `ls kuzatuv/integrator/` |
| 4-15 | inference: `service.py` с публичными функциями модуля | inference | M7 | `ls kuzatuv/inference/` |
| 4-16 | `kuzatuv/api/main.py` — сборка приложения, подключение всех роутеров | integration | M0 | файл; `curl /openapi.json` содержит все пути `/v1/...` |
| 4-17 | `kuzatuv/workers/collector.py` — процесс опроса каналов | collector | M1 | `python -m kuzatuv.workers.collector` стартует |
| 4-18 | `kuzatuv/workers/pipeline.py` — процесс-потребитель событий | integration | M0 | `python -m kuzatuv.workers.pipeline` стартует, регистрирует все handlers |
| 4-19 | `contracts/events/*.json` — JSON Schema каждого события (13 событий + cloudevent) | integration | FIN | `ls contracts/events/`; см. раздел 8 |
| 4-20 | `data/seeds/` — каналы | collector | M1 | `data/seeds/collector/` |
| 4-21 | `data/seeds/` — словари и правила | knowledge | M2 | `data/seeds/knowledge/` |
| 4-22 | `data/seeds/` — заблокированные домены | graph | M4 | `data/seeds/graph/` |
| 4-23 | `data/synthetic/` — синтетика для тестов и демо | synthetic_sandbox | M4 | `data/synthetic/make_synthetic.py` |
| 4-24 | `frontend/index.html` | frontend | M6 | файл существует |
| 4-25 | `migrations/` — Alembic, миграции каждой схемы | integration | M0 | `ls migrations/*/` |
| 4-26 | `tests/` — тесты по модулям | integration | M0 | `ls tests/` |
| 4-27 | В корне: `docker-compose.yml`, `Makefile`, `.env.example`, `CHANGELOG.md` | integration | M0 | `ls` |

## Раздел 5. Инфраструктура

| ID | Требование | Owner | Этап | Как проверить |
|---|---|---|---|---|
| 5-01 | compose-сервис `postgres`: образ `pgvector/pgvector:pg16`, порт 5432 | integration | M0 | `docker compose config` |
| 5-02 | compose-сервис `api`: команда `uvicorn kuzatuv.api.main:app`, порт 8000 | integration | M0 | `docker compose config`; `curl :8000/health` |
| 5-03 | compose-сервис `worker-collector`: `python -m kuzatuv.workers.collector` | integration | M1 | `docker compose config`; `docker compose logs worker-collector` без traceback |
| 5-04 | compose-сервис `worker-pipeline`: `python -m kuzatuv.workers.pipeline` | integration | M0 | `docker compose config`; логи без traceback |
| 5-05 | compose-сервис `sandbox`: Playwright, порт 8100 только внутренний (не опубликован на хост) | integration | M8 | `docker compose config` — у sandbox нет `ports:` на хост |
| 5-06 | `sandbox` вызывается по HTTP только из pipeline (не из api, не из collector) | graph | M8 | `grep -rn "SANDBOX_URL\|sandbox_url" kuzatuv/` — только код, исполняемый в pipeline |
| 5-07 | compose-сервис `minio` (опционально): `minio/minio`, порт 9000 | integration | FIN | опционален; если есть — profile/не мешает `up` |
| 5-08 | Песочница в отдельной docker-сети без доступа к `postgres` | integration | M8 | `docker compose config`: сети sandbox ∩ сети postgres = ∅; `docker compose exec sandbox sh -c 'nc -zw2 postgres 5432'` → отказ |
| 5-09 | `.env.example`: `DATABASE_URL=postgresql+asyncpg://kuzatuv:kuzatuv@postgres:5432/kuzatuv` | integration | M0 | `grep DATABASE_URL .env.example` |
| 5-10 | `.env.example`: `BLOB_DIR=/data/blobs` | integration | M0 | grep; используется в `LocalBlobStore` |
| 5-11 | `.env.example`: `API_TOKEN_INSPECTOR=change-me-inspector` | integration | M0 | grep; читается в config |
| 5-12 | `.env.example`: `API_TOKEN_ADMIN=change-me-admin` | integration | M0 | grep; читается в config |
| 5-13 | `.env.example`: `PHONE_HMAC_SECRET=change-me-long-random` | integration | M0 | grep; используется в `hash_phone` |
| 5-14 | `.env.example`: `POLL_HOT_MINUTES=15`, реально управляет планировщиком | integration | M1 | grep + `kuzatuv/workers/collector.py` |
| 5-15 | `.env.example`: `POLL_COLD_MINUTES=60`, реально управляет планировщиком | integration | M1 | grep + воркер |
| 5-16 | `.env.example`: `TME_MAX_RPM=20`, реально ограничивает запросы | integration | M1 | grep + лимитер в collector |
| 5-17 | `.env.example`: `SANDBOX_URL=http://sandbox:8100`, используется клиентом песочницы | integration | M8 | grep |
| 5-18 | `.env.example`: `SCORE_YELLOW=30` | integration | M3 | grep; дефолт порогов при отсутствии rule_set |
| 5-19 | `.env.example`: `SCORE_RED=60` | integration | M3 | grep |
| 5-20 | Все переменные из `.env.example` объявлены в `core/config.py` (и наоборот: всё, что читает config, есть в `.env.example`) | core | M0 | сверка `config.py` ↔ `.env.example` |
| 5-21 | `make up` | integration | M0 | `make up` → сервисы подняты |
| 5-22 | `make down` | integration | M0 | `make down` |
| 5-23 | `make migrate` — создаёт все схемы и таблицы на пустой БД | integration | M0 | `make migrate` на чистом томе, `\dn`, `\dt *.*` |
| 5-24 | `make seed` — загружает каналы, словари, правила, цитаты, заблокированные домены; идемпотентен | integration | M2 | `make seed` дважды — нет дублей |
| 5-25 | `make test` — pytest + ruff + pip-audit | integration | M0 | `make -n test`; `make test` → 0 |
| 5-26 | `make demo` — загрузка синтетики и прогон конвейера | integration | M5 | `make demo` → печатает ID дела |

## Раздел 6. core

### 6.1 События: outbox

| ID | Требование | Owner | Этап | Как проверить |
|---|---|---|---|---|
| 6.1-01 | Таблица `core.outbox`, поле `id` uuid PK | core | M0 | схема |
| 6.1-02 | `outbox.id` генерируется как UUIDv7 (упорядочен по времени, версия = 7) | core | M0 | тест: `uuid.UUID(id).version == 7`, монотонность |
| 6.1-03 | `outbox.type` text (напр. `post.captured.v1`) | core | M0 | схема |
| 6.1-04 | `outbox.subject` text (напр. `post/daryo/139781`) | core | M0 | схема |
| 6.1-05 | `outbox.data` jsonb | core | M0 | схема |
| 6.1-06 | `outbox.created_at` timestamptz | core | M0 | схема |
| 6.1-07 | `outbox.processed_at` timestamptz null | core | M0 | схема |
| 6.1-08 | `outbox.attempts` int default 0 | core | M0 | схема |
| 6.1-09 | `outbox.last_error` text null | core | M0 | схема |
| 6.1-10 | `publish(session, type, subject, data)` — сигнатура как в ТЗ | core | M0 | `kuzatuv/core/events.py` |
| 6.1-11 | `publish` пишет строку в той же транзакции, что и данные (не коммитит сам; rollback данных откатывает событие) | core | M0 | тест: rollback → строки в outbox нет |
| 6.1-12 | Все модули публикуют события только через `publish` в одной транзакции со своими данными | integration | FIN | `grep -rn "publish(" kuzatuv/` — передаётся та же session; нет отдельного commit до publish |
| 6.1-13 | Потребитель: `SELECT … WHERE processed_at IS NULL ORDER BY id LIMIT 50 FOR UPDATE SKIP LOCKED` | core | M0 | код consumer loop: `with_for_update(skip_locked=True)`, `limit(50)`, `order_by(id)` |
| 6.1-14 | Потребитель вызывает все зарегистрированные обработчики события и ставит `processed_at` | core | M0 | тест outbox |
| 6.1-15 | При ошибке обработчика `attempts += 1`, `last_error` заполняется, событие остаётся необработанным | core | M0 | тест с падающим обработчиком |
| 6.1-16 | После 5 попыток — пропуск события с `last_error` (больше не выбирается, не блокирует очередь) | core | M0 | тест: 5 падений → событие пропускается, следующие обрабатываются |
| 6.1-17 | Таблица `core.inbox(event_id, handler, processed_at)`, уникальность `(event_id, handler)` | core | M0 | схема |
| 6.1-18 | Обработчик пропускает уже обработанное событие (по inbox) — повторный прогон не вызывает обработчик второй раз | core | M0 | тест идемпотентности outbox |
| 6.1-19 | Формат события — CloudEvents 1.0: поля `specversion`, `id`, `type`, `source`, `subject`, `time`, `data` | core | M0 | модель `CloudEvent`; тест сериализации |
| 6.1-20 | `specversion` = `"1.0"`, `source` = `kuzatuv/<module>` (как в примере раздела 8), `time` — UTC ISO-8601 | core | M0 | тест |
| 6.1-21 | Схема конверта `contracts/events/cloudevent.json` | integration | M0 | файл валиден как JSON Schema |
| 6.1-22 | Механизм регистрации обработчиков (type → handlers) и реестр подключён в `workers/pipeline.py` для всех модулей | integration | M0 | `kuzatuv/workers/pipeline.py`; тест: все пары «событие → слушатель» из раздела 8 зарегистрированы |
| 6.1-23 | Юнит-тест outbox (идемпотентность) существует и зелёный | core | M0 | `pytest tests/core -k outbox` |
| 6.1-24 | События валидируются против `contracts/events/<type>.json` (тест-контракт на каждое публикуемое событие) | integration | FIN | `pytest tests/integration -k contract` |

### 6.2 Нормализация текста

| ID | Требование | Owner | Этап | Как проверить |
|---|---|---|---|---|
| 6.2-01 | `normalize(text) -> NormalizedText` с полями `clean` и `flags` | core | M0 | `kuzatuv/core/text.py` |
| 6.2-02 | Кириллица→латиница: `ў→o'` | core | M0 | `pytest tests/core -k normalize` |
| 6.2-03 | `қ→q` | core | M0 | тот же тест |
| 6.2-04 | `ғ→g'` | core | M0 | тот же тест |
| 6.2-05 | `ҳ→h` | core | M0 | тот же тест |
| 6.2-06 | `ш→sh` | core | M0 | тот же тест |
| 6.2-07 | `ч→ch` | core | M0 | тот же тест |
| 6.2-08 | `ё→yo` | core | M0 | тот же тест |
| 6.2-09 | `ю→yu` | core | M0 | тот же тест |
| 6.2-10 | `я→ya` | core | M0 | тот же тест |
| 6.2-11 | `ц→ts` | core | M0 | тот же тест |
| 6.2-12 | «и т.д.»: полная таблица остальных букв узбекской и русской кириллицы (а-я, щ, ъ, ь, э, ы, ж, й …) | core | M0 | тест: после normalize в `clean` нет кириллических символов |
| 6.2-13 | Русский текст тоже транслитерируется для сравнения (`казино` → `kazino`) | core | M0 | тест |
| 6.2-14 | Оригинал хранится отдельно (normalize не мутирует вход; `text_raw` сохраняется без изменений) | core | M0 | тест; `posts.text_raw` |
| 6.2-15 | Нижний регистр | core | M0 | тест |
| 6.2-16 | Апострофы `ʻ ʼ ' ‘ ’` и обратный апостроф → `'` (все 6 вариантов) | core | M0 | параметризованный тест |
| 6.2-17 | Удаление символов внутри слов: `k@zino` → `kazino` | core | M0 | тест |
| 6.2-18 | `к.а.з.и.н.о` → `kazino` | core | M0 | тест |
| 6.2-19 | `к а з и н о` → `kazino` (разрядка пробелами) | core | M0 | тест |
| 6.2-20 | Замена гомоглифов: латинская `a` в кириллическом слове и наоборот (`кaзино` с лат. a → `kazino`; кир. `о` в латинском слове) | core | M0 | тест в обе стороны |
| 6.2-21 | `flags.mixed_script = True`, если в одном слове кириллица и латиница | core | M0 | тест (и False для чистого текста и для текста, где языки в разных словах) |
| 6.2-22 | `flags.obfuscated = True`, если шаг 3 что-то изменил (и False для обычного текста, включая обычные пробелы/пунктуацию) | core | M0 | тест, включая отрицательные примеры |
| 6.2-23 | Юнит-тесты `normalize` существуют и зелёные | core | M0 | `pytest tests/core -k normalize -q` |

### 6.3 Порты

| ID | Требование | Owner | Этап | Как проверить |
|---|---|---|---|---|
| 6.3-01 | `BlobStore(Protocol)`: `async put(data: bytes, content_type: str) -> str` возвращает sha256; путь = sha256 | core | M0 | `ports.py`; тест `put` → `hashlib.sha256(data).hexdigest()` |
| 6.3-02 | `BlobStore.get(sha256) -> bytes` (async) | core | M0 | тест round-trip |
| 6.3-03 | `OCR(Protocol)`: `read(image: bytes) -> list[OcrWord]` | core | M0 | `ports.py` |
| 6.3-04 | `OcrWord`: слово, уверенность, bbox | core | M0 | `ports.py` |
| 6.3-05 | `ImageEmbedder(Protocol)`: `embed(image: bytes) -> list[float]` — 512 чисел | core | M0 | `ports.py`; тест длины в `tests/inference` |
| 6.3-06 | `Hasher` — интерфейс (PDQ: bits + quality) | core | M0 | `ports.py` |
| 6.3-07 | `BlobStore.put` дедуплицирует по SHA-256: тот же файл не пишется дважды | core | M0 | тест: второй `put` не меняет mtime/не пишет |
| 6.3-08 | `LocalBlobStore` пишет в `BLOB_DIR` | core | M0 | тест с tmp_path |

### 6.4 Безопасность (core)

| ID | Требование | Owner | Этап | Как проверить |
|---|---|---|---|---|
| 6.4-01 | Заголовок `Authorization: Bearer <token>` | core | M0 | `curl -H "Authorization: Bearer x"` → 401; с верным → 200 |
| 6.4-02 | Токен `API_TOKEN_INSPECTOR` → роль `inspector` | core | M0 | тест `tests/core -k security` |
| 6.4-03 | Токен `API_TOKEN_ADMIN` → роль `admin` | core | M0 | тест |
| 6.4-04 | Зависимость проверки роли (require_role) — неверная роль → 403, нет/неверный токен → 401 | core | M0 | тест |
| 6.4-05 | Сравнение токенов постоянного времени (`hmac.compare_digest`/`secrets.compare_digest`) | core | M0 | `security.py` |
| 6.4-06 | `hash_phone(raw) -> str` = HMAC-SHA256(`PHONE_HMAC_SECRET`, нормализованный номер) | core | M0 | тест: сверка с `hmac.new(secret, b"998901234567", sha256).hexdigest()` |
| 6.4-07 | Нормализация номера к `998XXXXXXXXX`: `+998 (90) 123-45-67`, `998901234567`, `+998-90-123-45-67` дают один хеш | core | M0 | параметризованный тест |
| 6.4-08 | `mask_phone(raw) -> "+998 90 ***-**-12"` (код оператора и 2 последние цифры, формат точно как в ТЗ) | core | M0 | тест: `mask_phone("+998901234512") == "+998 90 ***-**-12"` |

---

## Раздел 7.1 collector

| ID | Требование | Owner | Этап | Как проверить |
|---|---|---|---|---|
| 7.1-01 | `collector.channels.id` PK | collector | M1 | схема |
| 7.1-02 | `channels.username` unique | collector | M1 | схема |
| 7.1-03 | `channels.title` | collector | M1 | схема |
| 7.1-04 | `channels.subscribers` | collector | M1 | схема |
| 7.1-05 | `channels.priority` ∈ `hot`/`cold` | collector | M1 | схема (CHECK/Enum) |
| 7.1-06 | `channels.enabled` | collector | M1 | схема; выключенный канал не опрашивается (тест) |
| 7.1-07 | `channels.source` ∈ `seed`/`olx`/`discovered`/`committee` | collector | M1 | схема |
| 7.1-08 | `channels.last_polled_at` — обновляется при опросе | collector | M1 | схема + тест |
| 7.1-09 | `channels.created_at` | collector | M1 | схема |
| 7.1-10 | `collector.posts.id` PK | collector | M1 | схема |
| 7.1-11 | `posts.channel_id` FK → channels | collector | M1 | схема |
| 7.1-12 | `posts.message_id` | collector | M1 | схема |
| 7.1-13 | unique `(channel_id, message_id)` | collector | M1 | схема |
| 7.1-14 | `posts.published_at` | collector | M1 | схема; парсится из `<time datetime>` |
| 7.1-15 | `posts.edited_at` | collector | M1 | схема; заполняется при изменении |
| 7.1-16 | `posts.text_raw` | collector | M1 | схема |
| 7.1-17 | `posts.text_html_sha256` — SHA-256 сырого HTML поста, blob сохранён | collector | M1 | схема + тест |
| 7.1-18 | `posts.text_sha256` | collector | M1 | схема |
| 7.1-19 | `posts.views` (парсинг `1.2K`, `3.4M`) | collector | M1 | схема + тест парсера |
| 7.1-20 | `posts.has_reklama_mark` | collector | M1 | схема |
| 7.1-21 | `posts.links` jsonb — все href | collector | M1 | схема + тест |
| 7.1-22 | `posts.mentions` jsonb | collector | M1 | схема + тест |
| 7.1-23 | `posts.media` jsonb — список sha256 картинок | collector | M1 | схема + тест |
| 7.1-24 | `posts.first_seen_at` | collector | M1 | схема |
| 7.1-25 | `posts.last_seen_at` — обновляется при повторном опросе | collector | M1 | схема + тест |
| 7.1-26 | `posts.deleted_from` | collector | M10 | схема |
| 7.1-27 | `posts.deleted_to` | collector | M10 | схема |
| 7.1-28 | `posts.gap_after_min` | collector | M1 | схема |
| 7.1-29 | `collector.post_checks.post_id` | collector | M10 | схема |
| 7.1-30 | `post_checks.checked_at` | collector | M10 | схема |
| 7.1-31 | `post_checks.result` ∈ `ok`/`edited`/`deleted`/`album` | collector | M10 | схема |
| 7.1-32 | Планировщик: каналы `hot` — раз в `POLL_HOT_MINUTES` | collector | M1 | код воркера + тест выбора каналов «к опросу» |
| 7.1-33 | Планировщик: каналы `cold` — раз в `POLL_COLD_MINUTES` | collector | M1 | то же |
| 7.1-34 | Общий лимит `TME_MAX_RPM` запросов в минуту (на все каналы, включая embed-перепроверки) | collector | M1 | тест лимитера (моки времени) |
| 7.1-35 | Случайная задержка 0–3 с перед запросом | collector | M1 | код: `random.uniform(0, 3)`; тест с подменой sleep |
| 7.1-36 | При 429 — пауза 60 → 120 → 300 с (эскалация, сброс после успеха) | collector | M1 | тест respx: 429×3 → sleep вызван с 60, 120, 300 |
| 7.1-37 | `GET https://t.me/s/<username>` | collector | M1 | тест respx |
| 7.1-38 | История — `?before=<message_id>` | collector | M1 | тест respx: второй запрос с `before` |
| 7.1-39 | Парсинг selectolax: `data-post` → username, message_id | collector | M1 | тест на фикстуре |
| 7.1-40 | Парсинг: время публикации | collector | M1 | тест на фикстуре |
| 7.1-41 | Парсинг: текст | collector | M1 | тест на фикстуре |
| 7.1-42 | Парсинг: просмотры | collector | M1 | тест на фикстуре |
| 7.1-43 | Парсинг: ссылки (все href) | collector | M1 | тест на фикстуре |
| 7.1-44 | Парсинг: картинки — URL из `style="background-image:url(...)"` | collector | M1 | тест на фикстуре |
| 7.1-45 | Новый пост: сырой HTML → `BlobStore` | collector | M1 | тест: blob с `text_html_sha256` существует |
| 7.1-46 | Новый пост: картинки скачиваются → `BlobStore` | collector | M1 | тест respx |
| 7.1-47 | Новый пост: строка в `posts` | collector | M1 | тест |
| 7.1-48 | Новый пост: событие `post.captured.v1` в той же транзакции | collector | M1 | тест: строка в outbox |
| 7.1-49 | Изменился `text_sha256` → `post.edited.v1` (+ обновление текста, `edited_at`) | collector | M1 | тест повторного опроса с изменённым текстом |
| 7.1-50 | `has_reklama_mark`: `#reklama` (после нормализации) | collector | M1 | тест |
| 7.1-51 | `has_reklama_mark`: `reklama` | collector | M1 | тест |
| 7.1-52 | `has_reklama_mark`: `реклама` | collector | M1 | тест |
| 7.1-53 | `has_reklama_mark`: `#ad` (и не срабатывает на `ad` внутри слов, напр. `advokat`, `salad`) | collector | M1 | тест + отрицательный |
| 7.1-54 | `gap_after_min`: минуты до следующего поста канала | collector | M1 | тест |
| 7.1-55 | Перепроверки через 1, 24, 48 ч после поста | collector | M10 | код планирования + тест «какие посты к перепроверке» |
| 7.1-56 | Перепроверка запросом `https://t.me/<username>/<id>?embed=1` | collector | M10 | тест respx |
| 7.1-57 | Ответ «Post not found» → `deleted_from`/`deleted_to` заполнены (интервал между последней успешной проверкой и текущей) | collector | M10 | тест |
| 7.1-58 | Удаление → событие `post.deleted.v1` | collector | M10 | тест outbox |
| 7.1-59 | Альбом отличается по наличию медиа-группы в ответе (`result='album'`, не считается удалением) | collector | M10 | тест на фикстуре embed-альбома |
| 7.1-60 | Каждая перепроверка пишет строку `post_checks` с результатом `ok`/`edited`/`deleted`/`album` | collector | M10 | тест |
| 7.1-61 | Пропуски в номерах: для соседних `a < k < b` без поста `k` — проверка `embed` для `k` | collector | M10 | тест |
| 7.1-62 | Пропуск не найден → запись-заглушка `posts` с `deleted_from=published_at(a)`, `deleted_to=published_at(b)` | collector | M10 | тест |
| 7.1-63 | Подписка на `source.discovered.v1`: добавить канал `source='discovered'`, `priority='hot'` (идемпотентно, существующий не дублируется) | collector | M7 | `kuzatuv/collector/handlers.py` + тест |
| 7.1-64 | API `GET /v1/channels` | collector | M1 | curl |
| 7.1-65 | API `POST /v1/channels` | collector | M1 | curl |
| 7.1-66 | API `PATCH /v1/channels` (изменение priority/enabled и т.п.) | collector | M1 | curl |
| 7.1-67 | API `GET /v1/posts?channel=&since=` — оба фильтра работают | collector | M1 | curl |
| 7.1-68 | `collector.service` — публичные функции для соседей (пост по id с каналом/текстом/media/links, добавление каналов, список каналов) | collector | M1 | `kuzatuv/collector/service.py` |
| 7.1-69 | Приёмка: сохранённая HTML-фикстура `t.me/s/daryo` в репозитории (реальная страница, не самодельная из 2 постов) | collector | M1 | `ls tests/collector/fixtures/` |
| 7.1-70 | Приёмка: парсер извлекает из фикстуры ≥ 15 постов со всеми полями | collector | M1 | `pytest tests/collector -k daryo` |
| 7.1-71 | Приёмка: повторный опрос не создаёт дублей (ни постов, ни событий `post.captured`) | collector | M1 | тест |
| 7.1-72 | Приёмка: при 429 краулер ждёт | collector | M1 | тест (см. 7.1-36) |
| 7.1-73 | Сид каналов `data/seeds/collector/` (≥ 50 реальных публичных каналов для критерия M1), загружается `make seed` с `source='seed'` | collector | M1 | `wc -l data/seeds/collector/*`; `make seed` |
| 7.1-74 | Схемы событий `contracts/events/post.captured.v1.json`, `post.edited.v1.json`, `post.deleted.v1.json` | collector | M1 | файлы + контракт-тест |
| 7.1-75 | Упоминания (`@username`, `t.me/<username>`) извлекаются в `posts.mentions` | collector | M1 | тест |
| 7.1-76 | Миграция схемы `collector` (`migrations/collector/`) | collector | M1 | `make migrate` |

## Раздел 7.2 smart_search

| ID | Требование | Owner | Этап | Как проверить |
|---|---|---|---|---|
| 7.2-01 | `smart_search.image_index.media_sha256` PK | smart_search | M7 | схема |
| 7.2-02 | `image_index.post_id` | smart_search | M7 | схема |
| 7.2-03 | `image_index.pdq` bit(256) | smart_search | M7 | схема |
| 7.2-04 | `image_index.pdq_quality` int | smart_search | M7 | схема |
| 7.2-05 | `image_index.clip` vector(512) (pgvector) | smart_search | M7 | схема |
| 7.2-06 | `smart_search.text_index.post_id` PK | smart_search | M7 | схема |
| 7.2-07 | `text_index.minhash` bytea | smart_search | M7 | схема |
| 7.2-08 | `text_index.text_norm` | smart_search | M7 | схема |
| 7.2-09 | `creative_groups`: `id`, `created_at` | smart_search | M7 | схема |
| 7.2-10 | `creative_group_members.group_id` | smart_search | M7 | схема |
| 7.2-11 | `creative_group_members.post_id` | smart_search | M7 | схема |
| 7.2-12 | `creative_group_members.similarity` | smart_search | M7 | схема |
| 7.2-13 | Обработчик `post.captured.v1` | smart_search | M7 | `handlers.py`, зарегистрирован в pipeline |
| 7.2-14 | Для каждой картинки поста — PDQ через inference | smart_search | M7 | тест: строка в `image_index` на каждую картинку |
| 7.2-15 | Для каждой картинки — CLIP-эмбеддинг через inference | smart_search | M7 | тест |
| 7.2-16 | MinHash: 128 перестановок | smart_search | M7 | `num_perm=128` в inference; тест |
| 7.2-17 | MinHash: шинглы по 3 слова | smart_search | M7 | тест |
| 7.2-18 | MinHash считается по нормализованному тексту + OCR-тексту картинок | smart_search | M7 | код обработчика; тест |
| 7.2-19 | Формула: `sim = 0.35 × (1 − hamming/256) + 0.65 × cosine(clip)`, в процентах | smart_search | M7 | юнит-тест формулы на фиксированных векторах |
| 7.2-20 | Порог `≥ 88` — та же кампания | smart_search | M7 | константа + тест |
| 7.2-21 | Диапазон `72–88` — вероятно та же (отдельная метка в ответе) | smart_search | M7 | тест/ответ API |
| 7.2-22 | Сходство текста: Jaccard по MinHash `≥ 0.8` — та же формулировка | smart_search | M7 | тест |
| 7.2-23 | Найдено совпадение → добавить в существующую группу или создать новую | smart_search | M7 | тест |
| 7.2-24 | Публикация `creative.grouped.v1` | smart_search | M7 | тест outbox |
| 7.2-25 | Совпадение в канале, которого нет в `collector.channels` (по ссылке или упоминанию) → `source.discovered.v1` (проверка наличия канала — через `collector.service`) | smart_search | M7 | тест |
| 7.2-26 | API `POST /v1/search/image` (multipart) | smart_search | M7 | `curl -F file=@img.png` |
| 7.2-27 | API `GET /v1/search/text?q=` | smart_search | M7 | curl |
| 7.2-28 | API `GET /v1/creative-groups/{id}` | smart_search | M7 | curl |
| 7.2-29 | Приёмка: пара «оригинал / обрезка» ≥ 88 (реальные PDQ и CLIP, не моки) | smart_search | M7 | `pytest tests/smart_search -k crop` |
| 7.2-30 | Приёмка: пара «оригинал / с водяным знаком» ≥ 88 | smart_search | M7 | тест |
| 7.2-31 | Приёмка: пара «оригинал / пережатие» ≥ 88 | smart_search | M7 | тест |
| 7.2-32 | Приёмка: разные картинки < 72 | smart_search | M7 | тест |
| 7.2-33 | «Сам не краулит»: в модуле нет HTTP-запросов наружу | smart_search | M7 | `grep -rn httpx kuzatuv/smart_search/` — пусто |
| 7.2-34 | `smart_search.service`: функция «похожие на пост/креатив» и «сходство с креативом из подтверждённого дела» для classificator/cases/graph | smart_search | M7 | `service.py` |
| 7.2-35 | Схема события `contracts/events/creative.grouped.v1.json` | smart_search | M7 | файл + контракт-тест |
| 7.2-36 | Схема события `contracts/events/source.discovered.v1.json` (общая для smart_search и graph) | smart_search | M7 | файл + контракт-тест |
| 7.2-37 | Миграция схемы `smart_search` (`migrations/smart_search/`), включая расширение `vector` | smart_search | M7 | `make migrate` |
| 7.2-38 | Юнит-тест «сходство картинок» (раздел 11) | smart_search | M7 | `pytest tests/smart_search -q` |

## Раздел 7.3 knowledge

| ID | Требование | Owner | Этап | Как проверить |
|---|---|---|---|---|
| 7.3-01 | `knowledge.legal_texts.id` | knowledge | M2 | схема |
| 7.3-02 | `legal_texts.law` (напр. «ЗРУ-776 О рекламе») | knowledge | M2 | схема |
| 7.3-03 | `legal_texts.article` | knowledge | M2 | схема |
| 7.3-04 | `legal_texts.part` | knowledge | M2 | схема |
| 7.3-05 | `legal_texts.text` | knowledge | M2 | схема |
| 7.3-06 | `legal_texts.url` (lex.uz), обязательное (NOT NULL) | knowledge | M2 | схема; POST без url → 422 |
| 7.3-07 | `legal_texts.edition_date` | knowledge | M2 | схема |
| 7.3-08 | `legal_texts.tsv` tsvector для полнотекстового поиска (заполняется автоматически, индекс GIN) | knowledge | M2 | схема |
| 7.3-09 | `dictionaries.id` | knowledge | M2 | схема |
| 7.3-10 | `dictionaries.code` | knowledge | M2 | схема |
| 7.3-11 | `dictionaries.title` | knowledge | M2 | схема |
| 7.3-12 | `dictionary_terms.dictionary_id` | knowledge | M2 | схема |
| 7.3-13 | `dictionary_terms.term` | knowledge | M2 | схема |
| 7.3-14 | `dictionary_terms.lang` ∈ `uz_lat`/`uz_cyr`/`ru` | knowledge | M2 | схема |
| 7.3-15 | `dictionary_terms.fuzzy` bool | knowledge | M2 | схема |
| 7.3-16 | `rules.id` | knowledge | M2 | схема |
| 7.3-17 | `rules.code` | knowledge | M2 | схема |
| 7.3-18 | `rules.title` | knowledge | M2 | схема |
| 7.3-19 | `rules.feature` — имя признака из 7.4 | knowledge | M2 | схема |
| 7.3-20 | `rules.weight` int | knowledge | M2 | схема |
| 7.3-21 | `rules.params` jsonb | knowledge | M2 | схема |
| 7.3-22 | `rules.legal_text_id` FK → legal_texts | knowledge | M2 | схема |
| 7.3-23 | `rules.status` ∈ `draft`/`review`/`active`/`retired` | knowledge | M2 | схема |
| 7.3-24 | `rules.version` int | knowledge | M2 | схема |
| 7.3-25 | `rules.valid_from` | knowledge | M2 | схема |
| 7.3-26 | `rules.valid_to` | knowledge | M2 | схема |
| 7.3-27 | `rules.created_by` | knowledge | M2 | схема |
| 7.3-28 | `rules.approved_by` | knowledge | M2 | схема |
| 7.3-29 | `rule_sets.version` PK | knowledge | M2 | схема |
| 7.3-30 | `rule_sets.published_at` | knowledge | M2 | схема |
| 7.3-31 | `rule_sets.thresholds` jsonb (`{"yellow":30,"red":60}`) | knowledge | M2 | схема; сид/дефолт из `SCORE_YELLOW`/`SCORE_RED` |
| 7.3-32 | `rule_sets.rules` jsonb — снимок активных правил **и словарей** | knowledge | M2 | `curl /v1/rule-sets/active` содержит и правила, и термины словарей |
| 7.3-33 | Правило становится `active` только после `approve` (нельзя создать/PATCH-нуть сразу в `active`) | knowledge | M2 | curl: POST/PATCH со `status=active` → отказ |
| 7.3-34 | `approve` — другим пользователем (в MVP — роль `admin`); inspector-токен → 403; `approved_by` ≠ `created_by` | knowledge | M2 | curl + тест |
| 7.3-35 | `POST /v1/rule-sets/publish` собирает снимок всех активных правил и словарей в новую версию `rule_sets` (version+1) | knowledge | M2 | curl + тест |
| 7.3-36 | `publish` публикует `rules.published.v1` в той же транзакции | knowledge | M2 | тест outbox |
| 7.3-37 | `GET /v1/legal-texts/search?q=` — `websearch_to_tsquery('simple', q)` | knowledge | M2 | код запроса; curl |
| 7.3-38 | Поиск возвращает `ts_headline` для выделения | knowledge | M2 | curl: в ответе фрагмент с `<b>`/маркерами |
| 7.3-39 | CRUD `/v1/rules` (GET list, GET one, POST, PATCH/PUT, DELETE/retire) | knowledge | M2 | curl |
| 7.3-40 | CRUD `/v1/dictionaries` (включая управление терминами) | knowledge | M2 | curl |
| 7.3-41 | CRUD `/v1/legal-texts` | knowledge | M2 | curl |
| 7.3-42 | `POST /v1/rules/{id}/approve` | knowledge | M2 | curl |
| 7.3-43 | `POST /v1/rule-sets/publish` (эндпоинт) | knowledge | M2 | curl |
| 7.3-44 | `GET /v1/rule-sets/active` — последняя опубликованная версия | knowledge | M2 | curl |
| 7.3-45 | Сиды: 9 правил из 7.4 (по одному на каждый код признака, со стартовыми весами 40/40/35/20/20/15/15/15/10) | knowledge | M2 | `data/seeds/knowledge/`; после `make seed`: `SELECT feature, weight FROM knowledge.rules` |
| 7.3-46 | Сид: словарь `gambling` на трёх языках (uz_lat, uz_cyr, ru), 15–40 терминов | knowledge | M2 | подсчёт терминов по lang в сид-файле |
| 7.3-47 | Сид: словарь `promises`, три языка, 15–40 терминов; включает «kafolatlangan daromad», «гарантированный доход», «100% natija», «davolaydi» | knowledge | M2 | сид-файл |
| 7.3-48 | Сид: словарь `credit`, три языка, 15–40 терминов | knowledge | M2 | сид-файл |
| 7.3-49 | Сид: словарь `supplements`, три языка, 15–40 терминов | knowledge | M2 | сид-файл |
| 7.3-50 | Сид: словарь `discount`, три языка, 15–40 терминов | knowledge | M2 | сид-файл |
| 7.3-51 | Сид: словарь `reklama_mark` (в т.ч. `#reklama`, `reklama`, `реклама`, `#ad`) | knowledge | M2 | сид-файл |
| 7.3-52 | Сид: 5–10 цитат статей, у каждой заполнены `law`, `article`, `text`, `url` (lex.uz), `edition_date` | knowledge | M2 | сид-файл; `SELECT count(*) FROM knowledge.legal_texts WHERE url LIKE '%lex.uz%'` ∈ [5,10] |
| 7.3-53 | Каждое сид-правило связано с цитатой (`legal_text_id`), чтобы карточка показывала статью | knowledge | M2 | `SELECT count(*) FROM knowledge.rules WHERE legal_text_id IS NULL` = 0 для сидов |
| 7.3-54 | Тексты статей взяты с lex.uz вручную и сверены человеком (не выдуманы моделью); в сидах помечен статус сверки | knowledge | M2 H | needs_human: сверка текста и URL каждой цитаты на lex.uz; инструмент — поле/пометка `verified` или список в `kuzatuv/knowledge/NOTES.md` |
| 7.3-55 | Приёмка: публикация нового набора меняет баллы новых постов | knowledge | M3 | интеграционный тест: изменить вес → publish → новый пост получает новый балл |
| 7.3-56 | Приёмка: старые сигналы остаются со своей `rule_set_version` (не перезаписываются) | classificator | M3 | тот же тест: старый сигнал не изменён |
| 7.3-57 | `knowledge.service`: активный набор правил, словари, цитата по `legal_text_id`/`rule_id` — для classificator и cases | knowledge | M2 | `service.py` |
| 7.3-58 | Схема события `contracts/events/rules.published.v1.json` | knowledge | M2 | файл + контракт-тест |
| 7.3-59 | Сиды после `make seed` дают опубликованный активный набор (v1), иначе скоринг не работает «с нуля» | knowledge | M2 | чистая БД → `make migrate seed` → `curl /v1/rule-sets/active` = 200 |
| 7.3-60 | Запись в knowledge (CRUD, approve, publish) требует токена; изменение правил — аудит `created_by`/`approved_by` заполняются из роли/токена | knowledge | M2 | curl без токена → 401 |
| 7.3-61 | Миграция схемы `knowledge` (`migrations/knowledge/`) | knowledge | M2 | `make migrate` |
| 7.3-62 | Термины словарей запрещённых тем не дают ложных срабатываний на обычную лексику: многозначные слова (`tikish`/`тикиш` — «шить» и «ставить») заведены словосочетаниями (`pul tikish`, `stavka tikish`, `тикиб ютинг`) либо `exact_only`; легальная реклама ателье «kiyim tikish» из синтетики (`syn_moda_uz`) не получает `forbidden_topic` | knowledge | M3 | `make demo`: у поста `syn_moda_uz/3137` нет `forbidden_topic`; тест на сидах |

## Раздел 7.4 classificator

| ID | Требование | Owner | Этап | Как проверить |
|---|---|---|---|---|
| 7.4-01 | Балл 0–100 и статус каждому посту | classificator | M3 | тест |
| 7.4-02 | Вход: нормализованный текст поста (`core.text.normalize`) | classificator | M3 | код |
| 7.4-03 | Вход: OCR-текст картинок с bbox | classificator | M9 | тест: слово на картинке даёт признак с `source="ocr"` и `bbox` |
| 7.4-04 | Вход: ссылки поста | classificator | M3 | код |
| 7.4-05 | Вход: данные graph (через `graph.service`) | classificator | M4 | код |
| 7.4-06 | Вход: данные smart_search (через `smart_search.service`) | classificator | M7 | код |
| 7.4-07 | `forbidden_topic`: термин словаря `gambling` (и др. запрещённых) найден точно | classificator | M3 | тест |
| 7.4-08 | `forbidden_topic`: нечёткое совпадение rapidfuzz `partial_ratio ≥ 90` (для терминов с `fuzzy=true`) | classificator | M3 | тест: опечатка ловится, порог 90 в коде |
| 7.4-09 | `forbidden_topic` вес +40 | classificator | M3 | тест/сид |
| 7.4-10 | `blocked_domain`: конечный домен в списке заблокированных | classificator | M4 | тест |
| 7.4-11 | `blocked_domain`: домен помечен graph как зеркало | classificator | M4 | тест |
| 7.4-12 | `blocked_domain` вес +40 | classificator | M4 | тест/сид |
| 7.4-13 | `similar_to_confirmed`: smart_search сходство ≥ 88 с креативом из подтверждённого дела | classificator | M7 | тест |
| 7.4-14 | `similar_to_confirmed` вес +35 | classificator | M7 | тест/сид |
| 7.4-15 | `no_reklama_mark`: коммерческий пост по ссылке | classificator | M3 | тест |
| 7.4-16 | `no_reklama_mark`: коммерческий по боту | classificator | M3 | тест |
| 7.4-17 | `no_reklama_mark`: коммерческий по промокоду | classificator | M3 | тест |
| 7.4-18 | `no_reklama_mark`: коммерческий по цене | classificator | M3 | тест |
| 7.4-19 | `no_reklama_mark`: коммерческий по телефону | classificator | M3 | тест |
| 7.4-20 | `no_reklama_mark`: срабатывает только при `has_reklama_mark = false`; некоммерческий пост без пометки — не срабатывает | classificator | M3 | отрицательные тесты |
| 7.4-21 | `no_reklama_mark` вес +20 | classificator | M3 | тест/сид |
| 7.4-22 | `promise`: термин словаря `promises` | classificator | M3 | тест на 4 примера из ТЗ |
| 7.4-23 | `promise` вес +20 | classificator | M3 | тест/сид |
| 7.4-24 | `shared_promo_or_bot`: промокод или бот встречается в 3+ каналах (данные graph); при 2 — нет | classificator | M4 | тест граничный |
| 7.4-25 | `shared_promo_or_bot` вес +15 | classificator | M4 | тест/сид |
| 7.4-26 | `obfuscation`: `flags.mixed_script` или `flags.obfuscated` | classificator | M3 | тест |
| 7.4-27 | `obfuscation` вес +15 | classificator | M3 | тест/сид |
| 7.4-28 | `credit_no_warning`: термины `credit` есть, предупреждения о рисках нет; с предупреждением — не срабатывает | classificator | M3 | тест + отрицательный |
| 7.4-29 | `credit_no_warning` вес +15 | classificator | M3 | тест/сид |
| 7.4-30 | `supplement_discount`: термины `supplements` и `discount` в одном посте; только один из них — нет | classificator | M3 | тест + отрицательный |
| 7.4-31 | `supplement_discount` вес +10 | classificator | M3 | тест/сид |
| 7.4-32 | Веса берутся из активного `rule_set` (knowledge), не захардкожены в коде скоринга | classificator | M3 | тест 7.3-55; `grep -n "40\|35" kuzatuv/classificator/` |
| 7.4-33 | `score = min(100, Σ weights)` | classificator | M3 | тест: сумма > 100 → 100 |
| 7.4-34 | Статус: `< yellow` → `green` | classificator | M3 | граничный тест (29 → green, 30 → yellow) |
| 7.4-35 | Статус: `< red` → `yellow` | classificator | M3 | граничный тест (59 → yellow) |
| 7.4-36 | Статус: иначе `red` | classificator | M3 | граничный тест (60 → red) |
| 7.4-37 | Пороги берутся из `rule_sets.thresholds` | classificator | M3 | тест с другими порогами |
| 7.4-38 | `signals.id` | classificator | M3 | схема |
| 7.4-39 | `signals.post_id` | classificator | M3 | схема |
| 7.4-40 | `signals.score` | classificator | M3 | схема |
| 7.4-41 | `signals.status` | classificator | M3 | схема |
| 7.4-42 | `signals.rule_set_version` | classificator | M3 | схема |
| 7.4-43 | `signals.features` jsonb — массив объектов | classificator | M3 | схема |
| 7.4-44 | `features[].code` | classificator | M3 | тест |
| 7.4-45 | `features[].weight` | classificator | M3 | тест |
| 7.4-46 | `features[].rule_id` | classificator | M3 | тест |
| 7.4-47 | `features[].fragment` | classificator | M3 | тест |
| 7.4-48 | `features[].source`: `"text"` \| `"ocr"` | classificator | M3 | тест |
| 7.4-49 | `features[].bbox` (опционально, для OCR) | classificator | M9 | тест |
| 7.4-50 | `signals.created_at` | classificator | M3 | схема |
| 7.4-51 | `signals.recomputed_from` — id предыдущего сигнала; пересчёт создаёт новый сигнал, старый не изменяется | classificator | M3 | тест пересчёта |
| 7.4-52 | `labels.post_id` | classificator | M3 | схема |
| 7.4-53 | `labels.label` ∈ `violation`/`ok` | classificator | M3 | схема |
| 7.4-54 | `labels.by_user` | classificator | M3 | схема |
| 7.4-55 | `labels.at` | classificator | M3 | схема |
| 7.4-56 | Пересчёт сигнала на `post.captured.v1` | classificator | M3 | handlers + тест |
| 7.4-57 | Пересчёт сигнала на `creative.grouped.v1` | classificator | M7 | handlers + тест |
| 7.4-58 | Пересчёт сигнала на `cluster.updated.v1` | classificator | M4 | handlers + тест |
| 7.4-59 | Статус `red` → событие `ad.flagged.v1` (data: `post_id`, `signal_id`, `score`, `rule_set_version`; subject `post/<channel>/<message_id>`) | classificator | M3 | тест outbox |
| 7.4-60 | `yellow` и `red` попадают в очередь cases (механизм доставки yellow в cases реализован: событие/вызов сервиса) | classificator | M5 | интеграционный тест: yellow-пост → дело |
| 7.4-61 | Нет зацикливания пересчётов (`cluster.updated` → пересчёт → `ad.flagged` → graph → `cluster.updated` …): повторный `ad.flagged` не публикуется, если балл/статус не изменились | classificator | M4 | `make demo` завершается, outbox опустошается; тест |
| 7.4-62 | `python -m kuzatuv.classificator.recalibrate` запускается | classificator | M12 | команда на БД с labels |
| 7.4-63 | recalibrate: логистическая регрессия на `labels`, признаки — бинарные коды | classificator | M12 | код + тест на синтетических метках |
| 7.4-64 | recalibrate: новые веса = коэффициенты, приведённые к шкале 0–40 | classificator | M12 | тест: все веса ∈ [0, 40] |
| 7.4-65 | recalibrate: результат — черновик правил (`status='draft'`, через `knowledge.service`) для утверждения, не автоматическая замена активных | classificator | M12 | тест: активные правила не изменились, появились draft |
| 7.4-66 | recalibrate печатает/сохраняет отчёт с новыми весами-черновиками | classificator | M12 | вывод команды |
| 7.4-67 | Приёмка: нет пометки (+20) + `kazino` (+40) + похожий креатив (+35) → 95, `red` | classificator | M3 | `pytest tests/classificator -k "95 or plan_example"` |
| 7.4-68 | Приёмка: легальный магазин без пометки → 20, `green` | classificator | M3 | тест |
| 7.4-69 | Приёмка: `к@зино` ловится как `forbidden_topic` + `obfuscation` | classificator | M3 | тест |
| 7.4-70 | Без LLM: в модуле нет вызовов внешних AI | classificator | FIN | см. 0-06 |
| 7.4-71 | `classificator.service`: запись label (для cases), чтение сигнала по id/посту | classificator | M3 | `service.py` |
| 7.4-72 | Обработчик `post.edited.v1` — пересчёт сигнала | classificator | M3 | handlers + тест |
| 7.4-73 | Обработчик `post.deleted.v1` | classificator | M10 | handlers + тест |
| 7.4-74 | Обработчик `rules.published.v1` (обновление кэша/активной версии; старые сигналы не трогаются) | classificator | M3 | handlers + тест |
| 7.4-75 | Обработчик `domain.status_changed.v1` (пересчёт постов с этим доменом → `blocked_domain`) | classificator | M4 | handlers + тест |
| 7.4-76 | Обработчики `case.confirmed.v1`, `case.dismissed.v1` (в т.ч. основа для `similar_to_confirmed`) | classificator | M5 | handlers + тест |
| 7.4-77 | Схема события `contracts/events/ad.flagged.v1.json` (совпадает с примером раздела 8) | classificator | M3 | файл + контракт-тест |
| 7.4-78 | Миграция схемы `classificator` (`migrations/classificator/`) | classificator | M3 | `make migrate` |
| 7.4-79 | Юнит-тесты скоринга (раздел 11) зелёные | classificator | M3 | `pytest tests/classificator -q` |

## Раздел 7.5 graph

| ID | Требование | Owner | Этап | Как проверить |
|---|---|---|---|---|
| 7.5-01 | Улики извлекаются из `links` поста | graph | M4 | тест |
| 7.5-02 | Улики извлекаются из текста поста | graph | M4 | тест |
| 7.5-03 | Улики извлекаются из OCR-текста картинок | graph | M9 | тест |
| 7.5-04 | Улики извлекаются из HTML лендинга (трекеры) | graph | M4 | тест на HTML-фикстуре |
| 7.5-05 | Домен после редиректов: resolve всех href | graph | M4 | тест respx с цепочкой 301→302→200 |
| 7.5-06 | Таймаут resolve 10 с | graph | M4 | код: `timeout=10` |
| 7.5-07 | Цепочка редиректов сохраняется (`domains.redirect_chain`) | graph | M4 | тест |
| 7.5-08 | Регулярка бота: `@[A-Za-z0-9_]{3,32}bot\b`, без учёта регистра | graph | M4 | `pytest tests/graph -k regex`: `@Lucky_BOT` ловится, `@botanik` — нет |
| 7.5-09 | Регулярка телефона UZ: `\+?998[\s\-]?\(?\d{2}\)?[\s\-]?\d{3}[\s\-]?\d{2}[\s\-]?\d{2}` | graph | M4 | тест на 4+ форматах |
| 7.5-10 | Телефон → только `hash_phone()` (сырое значение не пишется в nodes/edges/логи/события) | graph | M4 | тест + `grep` по БД после `make demo`: `SELECT ... WHERE value ~ '998\d{9}'` = 0 по всем таблицам graph |
| 7.5-11 | Регулярка промокода: `(promokod\|промокод\|kod\|код)\s*[:\-]?\s*([A-Z0-9]{4,15})` | graph | M4 | тест: `promokod: LUCKY777`, `Промокод-ABCD`; длина 3 и 16 — нет |
| 7.5-12 | Яндекс Метрика: `ym\((\d{5,10}),\s*['"]init` | graph | M4 | тест |
| 7.5-13 | Яндекс Метрика: `mc\.yandex\.ru/watch/(\d+)` | graph | M4 | тест |
| 7.5-14 | Google: `G-[A-Z0-9]{6,12}` | graph | M4 | тест |
| 7.5-15 | Google: `UA-\d{4,10}-\d{1,4}` | graph | M4 | тест |
| 7.5-16 | Google: `GTM-[A-Z0-9]{4,8}` | graph | M4 | тест |
| 7.5-17 | Facebook Pixel: `fbq\(['"]init['"],\s*['"](\d{10,20})` | graph | M4 | тест |
| 7.5-18 | Редиректы: сначала `httpx` с `follow_redirects` | graph | M4 | код + тест respx |
| 7.5-19 | Если лендинг пустой или есть JS-редирект — запрос в `sandbox` (детектор пустого/JS-редиректа реализован) | graph | M8 | тест: HTML с `location.href=`/meta refresh → вызов sandbox (respx-мок `SANDBOX_URL`) |
| 7.5-20 | Sandbox: открыть URL, ждать 10 с | synthetic_sandbox | M8 | `sandbox/` код; `pytest tests/sandbox` |
| 7.5-21 | Sandbox возвращает финальный URL | synthetic_sandbox | M8 | тест/curl к sandbox |
| 7.5-22 | Sandbox возвращает HTML | synthetic_sandbox | M8 | тест/curl |
| 7.5-23 | Sandbox возвращает скриншот | synthetic_sandbox | M8 | тест/curl |
| 7.5-24 | Sandbox: без загрузок (downloads запрещены/отменяются) | synthetic_sandbox | M8 | код: `accept_downloads=False` + тест |
| 7.5-25 | Sandbox: без отправки форм (не кликает, не заполняет, submit блокируется) | synthetic_sandbox | M8 | код + тест |
| 7.5-26 | Скриншот лендинга сохраняется в BlobStore → `domains.screenshot_sha256` | graph | M8 | тест |
| 7.5-27 | `graph.nodes.id` | graph | M4 | схема |
| 7.5-28 | `nodes.type` ∈ `channel`/`domain`/`tracker`/`promo`/`bot`/`phone_hash`/`creative_group`/`text_print`/`legal_entity` (ровно 9, без `person`) | graph | M4 | схема CHECK/Enum |
| 7.5-29 | `nodes.value` | graph | M4 | схема |
| 7.5-30 | `nodes.first_seen_at` | graph | M4 | схема |
| 7.5-31 | unique `(type, value)` | graph | M4 | схема |
| 7.5-32 | `edges.id` | graph | M4 | схема |
| 7.5-33 | `edges.src_node` | graph | M4 | схема |
| 7.5-34 | `edges.dst_node` | graph | M4 | схема |
| 7.5-35 | `edges.evidence` (тип улики) | graph | M4 | схема |
| 7.5-36 | `edges.weight` | graph | M4 | схема |
| 7.5-37 | `edges.post_id` | graph | M4 | схема |
| 7.5-38 | `edges.created_at` | graph | M4 | схема |
| 7.5-39 | `clusters.id` | graph | M4 | схема |
| 7.5-40 | `clusters.confidence` | graph | M4 | схема |
| 7.5-41 | `clusters.roles` jsonb | graph | M4 | схема |
| 7.5-42 | `clusters.hypotheses` jsonb | graph | M4 | схема |
| 7.5-43 | `clusters.algo_version` | graph | M4 | схема |
| 7.5-44 | `clusters.updated_at` | graph | M4 | схема |
| 7.5-45 | `cluster_members.cluster_id` | graph | M4 | схема |
| 7.5-46 | `cluster_members.node_id` | graph | M4 | схема |
| 7.5-47 | `cluster_members.role` | graph | M4 | схема |
| 7.5-48 | `requests.id` | graph | M4 | схема |
| 7.5-49 | `requests.cluster_id` | graph | M4 | схема |
| 7.5-50 | `requests.addressee` ∈ `telegram`/`registrar`/`hosting`/`payment` | graph | M4 | схема |
| 7.5-51 | `requests.target` | graph | M4 | схема |
| 7.5-52 | `requests.draft_text` | graph | M4 | схема |
| 7.5-53 | `requests.status` | graph | M4 | схема |
| 7.5-54 | `domains.domain` PK | graph | M4 | схема |
| 7.5-55 | `domains.status` ∈ `new`/`mirror`/`requested`/`blocked`/`blocked_but_active` | graph | M4 | схема |
| 7.5-56 | `domains.trackers` jsonb | graph | M4 | схема |
| 7.5-57 | `domains.redirect_chain` jsonb | graph | M4 | схема |
| 7.5-58 | `domains.screenshot_sha256` | graph | M8 | схема |
| 7.5-59 | `domains.last_checked_at` | graph | M4 | схема |
| 7.5-60 | Затравка: `ad.flagged.v1` запускает расширение | graph | M4 | handlers + тест |
| 7.5-61 | Каждый `post.captured.v1` — накопление улик без расширения | graph | M4 | handlers + тест: узлы/рёбра есть, BFS не запускался |
| 7.5-62 | Улики поста → узлы и рёбра `channel —evidence→ entity` (идемпотентно: повтор не дублирует рёбра) | graph | M4 | тест |
| 7.5-63 | Расширение: BFS от узлов затравки по общим уликам в своей БД | graph | M4 | тест |
| 7.5-64 | BFS: глубина ≤ 3 | graph | M4 | тест на цепочке длиной 5 |
| 7.5-65 | BFS: узлов ≤ 500 | graph | M4 | тест на большом графе |
| 7.5-66 | BFS: остановка, если на шаге нет новых сильных рёбер | graph | M4 | тест |
| 7.5-67 | Каналы из упоминаний, которых нет в collector, → `source.discovered.v1` (проверка через `collector.service`) | graph | M4 | тест outbox |
| 7.5-68 | Склейка: union-find по сильным уликам (`domain`, `tracker`) | graph | M4 | тест |
| 7.5-69 | Затем `networkx.community.louvain_communities(weight='weight', seed=42)` по всему подграфу | graph | M4 | `grep -n "louvain_communities" kuzatuv/graph/` с `seed=42`, `weight='weight'` |
| 7.5-70 | Уверенность пары каналов: `P = 1 − Π(1 − wᵢ)` по группам улик | graph | M4 | `pytest tests/graph -k noisy_or` |
| 7.5-71 | Домен и его трекер — одна группа (берётся максимум) | graph | M4 | тест: домен+его трекер → 0.7, не 0.88 |
| 7.5-72 | Вес улики: общий домен 0.7 | graph | M4 | тест/константы |
| 7.5-73 | Вес: общий трекер 0.6 | graph | M4 | тест/константы |
| 7.5-74 | Вес: общий промокод 0.5 | graph | M4 | тест/константы |
| 7.5-75 | Вес: общий бот 0.5 | graph | M4 | тест/константы |
| 7.5-76 | Вес: общий хеш телефона 0.4 | graph | M4 | тест/константы |
| 7.5-77 | Вес: тот же текст (MinHash ≥ 0.8) 0.35 | graph | M7 | тест/константы; ребро `text_print` создаётся |
| 7.5-78 | Вес: креатив ≥ 88 — 0.3 | graph | M7 | тест/константы; ребро `creative_group` создаётся (обработчик `creative.grouped.v1`) |
| 7.5-79 | Роль `publisher` — канал с постами | graph | M4 | тест ролей |
| 7.5-80 | Роль `destination` — домен или бот, куда ведут ссылки | graph | M4 | тест ролей |
| 7.5-81 | Роль `intermediary` — одинаковые креативы волнами (3+ канала за 60 мин), разные конечные бренды | graph | M7 | тест |
| 7.5-82 | Роль `creative_origin` — канал, где креатив появился раньше всех | graph | M7 | тест |
| 7.5-83 | Первоисточник = `destination` с максимальным PageRank (`networkx.pagerank`, вес рёбер) в кластере | graph | M4 | тест |
| 7.5-84 | При равенстве PageRank — тот, чей креатив раньше | graph | M4 | тест |
| 7.5-85 | Гипотеза `operator` — один домен/трекер, партнёрские параметры в URL | graph | M4 | тест |
| 7.5-86 | Гипотеза `intermediary` — признаки из п. 6 | graph | M4 | тест |
| 7.5-87 | Гипотеза `coincidence` — только слабые улики | graph | M4 | тест |
| 7.5-88 | Вероятности гипотез нормированы в сумму 1 | graph | M4 | тест: `abs(sum - 1) < 1e-9` |
| 7.5-89 | Зеркала: домен с общим трекером с заблокированным → `domains.status = 'mirror'` | graph | M4 | тест |
| 7.5-90 | Запросы: для каждого `destination` без установленного владельца — черновик официального запроса (`graph.requests`) | graph | M4 | тест: после кластеризации есть строки `requests` |
| 7.5-91 | Шаблон(ы) запроса в `data/seeds/requests/` (под адресатов telegram/registrar/hosting/payment), текст на русском | graph | M4 | `ls data/seeds/requests/` |
| 7.5-92 | Событие `cluster.updated.v1` | graph | M4 | тест outbox |
| 7.5-93 | Событие `network.found.v1` — только для кластеров, где есть красный пост | graph | M4 | тест (и отрицательный) |
| 7.5-94 | Событие `domain.status_changed.v1` при смене статуса домена | graph | M4 | тест outbox |
| 7.5-95 | Запрещено: искать и хранить адреса, локации, ФИО, паспортные данные | graph | FIN | см. 0-08 |
| 7.5-96 | Запрещено: «раскрывать» фейковые аккаунты (нет деанонимизации, сопоставления аккаунт↔человек) | graph | FIN | ревью кода graph |
| 7.5-97 | Запрещено: сохранять телефон в открытом виде вне сырого текста поста (в т.ч. в `links`-производных, events.data, graph, cases, логах) | graph | FIN | после `make demo`: дамп всех таблиц кроме `collector.posts.text_raw` и blob-HTML, `grep -E "998[0-9]{9}\|\+998 90 000"` — пусто |
| 7.5-98 | API `GET /v1/clusters/{id}` (узлы, улики, уверенность, роли, гипотезы; телефоны маской) | graph | M4 | curl |
| 7.5-99 | API `GET /v1/clusters?min_confidence=` | graph | M4 | curl: фильтр работает |
| 7.5-100 | API `GET /v1/domains?status=` | graph | M4 | curl |
| 7.5-101 | API `GET /v1/blocklist/export?format=csv` | graph | M4 | curl: валидный CSV |
| 7.5-102 | API `GET /v1/blocklist/export?format=xlsx` | graph | M4 | curl: файл открывается openpyxl |
| 7.5-103 | Приёмка: синтетика из 3 сетей и 10 шумовых каналов → ровно 3 кластера (шум не склеивается) | graph | M4 | `pytest tests/graph -k three_clusters` или `tests/integration` |
| 7.5-104 | Приёмка: ID Метрики + промокод + бот → 0.90 (1 − 0.4·0.5·0.5) | graph | M4 | тест noisy-OR |
| 7.5-105 | Приёмка: домен с трекером заблокированного помечен `mirror` | graph | M4 | тест |
| 7.5-106 | Сид заблокированных доменов `data/seeds/graph/` загружается `make seed` → `domains.status='blocked'` | graph | M4 | `make seed`; `curl "/v1/domains?status=blocked"` |
| 7.5-107 | `graph.service`: «промокод/бот в N каналах», «домен заблокирован/зеркало», кластер поста, импорт заблокированных доменов (для integrator), домены кластера (для cases) | graph | M4 | `service.py` |
| 7.5-108 | Обработчик `creative.grouped.v1` (узел `creative_group`, рёбра) | graph | M7 | handlers + тест |
| 7.5-109 | Схемы событий `cluster.updated.v1.json`, `network.found.v1.json`, `domain.status_changed.v1.json` | graph | M4 | файлы + контракт-тест |
| 7.5-110 | Юнит-тесты регулярок улик и noisy-OR (раздел 11) зелёные | graph | M4 | `pytest tests/graph -q` |
| 7.5-111 | Миграция схемы `graph` (`migrations/graph/`) | graph | M4 | `make migrate` |
| 7.5-112 | Статус домена `blocked_but_active`: заблокированный домен, который при проверке отвечает, получает этот статус | graph | M4 | тест |
| 7.5-113 | Статус домена `requested` выставляется при формировании запроса/выгрузки на блокировку | graph | M4 | тест/curl |
| 7.5-114 | Тексты черновиков запросов грамотны: без повторов слов («Регистратор домена домена …»), строка про зеркало выводится только для зеркал, статус домена — по-русски | graph | M4 | `SELECT draft_text FROM graph.requests` после `make demo`; тест |

## Раздел 7.6 cases

| ID | Требование | Owner | Этап | Как проверить |
|---|---|---|---|---|
| 7.6-01 | `cases.cases.id` | cases | M5 | схема |
| 7.6-02 | `cases.post_id` | cases | M5 | схема |
| 7.6-03 | `cases.signal_id` | cases | M5 | схема |
| 7.6-04 | `cases.cluster_id` | cases | M5 | схема; заполняется (обработчик `network.found.v1`) |
| 7.6-05 | `cases.status` ∈ `new`/`in_review`/`confirmed`/`dismissed` | cases | M5 | схема |
| 7.6-06 | `cases.assignee` | cases | M5 | схема |
| 7.6-07 | `cases.priority` float | cases | M5 | схема |
| 7.6-08 | `cases.created_at` | cases | M5 | схема |
| 7.6-09 | `decisions.id` | cases | M5 | схема |
| 7.6-10 | `decisions.case_id` | cases | M5 | схема |
| 7.6-11 | `decisions.decision` | cases | M5 | схема |
| 7.6-12 | `decisions.reason` | cases | M5 | схема |
| 7.6-13 | `decisions.rule_ids` jsonb | cases | M5 | схема |
| 7.6-14 | `decisions.decided_by` | cases | M5 | схема |
| 7.6-15 | `decisions.decided_at` | cases | M5 | схема |
| 7.6-16 | `evidence.id` | cases | M5 | схема |
| 7.6-17 | `evidence.case_id` | cases | M5 | схема |
| 7.6-18 | `evidence.kind` ∈ `post_html`/`image`/`landing_screenshot`/`act_pdf`/`act_json` | cases | M5 | схема |
| 7.6-19 | `evidence.sha256` | cases | M5 | схема |
| 7.6-20 | `evidence.captured_at` | cases | M5 | схема |
| 7.6-21 | На `ad.flagged.v1` — создать или обновить дело (одно дело на пост, без дублей) | cases | M5 | тест повторного события |
| 7.6-22 | На сигналы `yellow` — создать или обновить дело | cases | M5 | тест |
| 7.6-23 | `priority = score × ln(views + 1)` | cases | M5 | тест: score=95, views=1000 → 95·ln(1001) |
| 7.6-24 | `POST /v1/cases/{id}/decision` — роль `inspector` | cases | M5 | curl |
| 7.6-25 | Решение: только `confirmed` или `dismissed` (иное → 422) | cases | M5 | curl |
| 7.6-26 | Причина обязательна (пустая/отсутствует → 422) | cases | M5 | curl |
| 7.6-27 | Решение пишет строку в `classificator.labels` через `classificator.service` (confirmed→`violation`, dismissed→`ok`) | cases | M5 | тест; `grep -rn "classificator" kuzatuv/cases/` — только `.service` |
| 7.6-28 | Решение пишет строку `decisions` (в т.ч. `rule_ids`, `decided_by`, `decided_at`) и меняет `cases.status` | cases | M5 | тест |
| 7.6-29 | `GET /v1/cases/{id}/evidence.zip` | cases | M5 | curl → `unzip -l` |
| 7.6-30 | ZIP содержит `act.json` | cases | M5 | тест |
| 7.6-31 | ZIP содержит `act.pdf` (reportlab, валидный PDF, кириллица читается — шрифт с кириллицей) | cases | M5 | тест `%PDF`; визуальная проверка |
| 7.6-32 | Акт: что (текст/описание рекламы) | cases | M5 | `act.json` поля |
| 7.6-33 | Акт: где (канал) | cases | M5 | `act.json` |
| 7.6-34 | Акт: когда (время публикации и сбора) | cases | M5 | `act.json` |
| 7.6-35 | Акт: ссылка на пост | cases | M5 | `act.json` |
| 7.6-36 | Акт: балл | cases | M5 | `act.json` |
| 7.6-37 | Акт: признаки с фрагментами | cases | M5 | `act.json` |
| 7.6-38 | Акт: цитаты статей из knowledge (через `knowledge.service`) | cases | M5 | `act.json` содержит law/article/text/url |
| 7.6-39 | Акт: SHA-256 всех файлов пакета | cases | M5 | `act.json` |
| 7.6-40 | ZIP содержит исходный HTML поста | cases | M5 | тест |
| 7.6-41 | ZIP содержит картинки поста | cases | M5 | тест |
| 7.6-42 | ZIP содержит скриншот лендинга (если есть) | cases | M8 | тест |
| 7.6-43 | Строки `cases.evidence` создаются на каждый файл пакета с `sha256`, `captured_at` | cases | M5 | тест |
| 7.6-44 | Событие `case.confirmed.v1` | cases | M5 | тест outbox |
| 7.6-45 | Событие `case.dismissed.v1` | cases | M5 | тест outbox |
| 7.6-46 | Событие `evidence.packed.v1` | cases | M5 | тест outbox |
| 7.6-47 | API `GET /v1/queue?status=&min_score=` — оба фильтра, сортировка по `priority` убыв. | cases | M5 | curl |
| 7.6-48 | `GET /v1/cases/{id}`: пост | cases | M5 | curl |
| 7.6-49 | Карточка: признаки | cases | M5 | curl |
| 7.6-50 | Карточка: фрагменты (с позициями/текстом для подсветки, bbox для OCR) | cases | M5 | curl |
| 7.6-51 | Карточка: цитаты законов (текст + ссылка lex.uz) | cases | M5 | curl |
| 7.6-52 | Карточка: похожие (из smart_search) | cases | M7 | curl |
| 7.6-53 | Карточка: кластер (уверенность, роли, улики) | cases | M5 | curl |
| 7.6-54 | Карточка: домены (статусы, зеркало, скриншот) | cases | M5 | curl |
| 7.6-55 | Приёмка: без токена решение не принимается — 401 | cases | M5 | `curl -X POST /v1/cases/1/decision` → 401 |
| 7.6-56 | Приёмка: с токеном не-inspector (admin) — 403 | cases | M5 | curl с admin-токеном → 403 |
| 7.6-57 | Приёмка: ZIP содержит все файлы | cases | M5 | `pytest tests/cases -k zip` |
| 7.6-58 | Приёмка: SHA-256 файлов в ZIP совпадают с записанными в `act.json` и `cases.evidence` | cases | M5 | тест пересчитывает хеши |
| 7.6-59 | Обработчик `post.deleted.v1` (дело помечает, что пост удалён, с интервалом) | cases | M10 | handlers + тест |
| 7.6-60 | Обработчик `network.found.v1` (привязка `cluster_id` к делам кластера) | cases | M5 | handlers + тест |
| 7.6-61 | Схемы событий `case.confirmed.v1.json`, `case.dismissed.v1.json`, `evidence.packed.v1.json` | cases | M5 | файлы + контракт-тест |
| 7.6-62 | Миграция схемы `cases` (`migrations/cases/`) | cases | M5 | `make migrate` |
| 7.6-63 | `cases.service`: дела за период, счётчики, «креатив из подтверждённого дела» — для integrator/classificator | cases | M5 | `service.py` |
| 7.6-64 | Телефоны в карточке и акте — только маской | cases | M5 | curl/`act.json`: grep по сырому номеру синтетики — пусто (кроме сырого текста поста) |

## Раздел 7.7 integrator

| ID | Требование | Owner | Этап | Как проверить |
|---|---|---|---|---|
| 7.7-01 | `POST /v1/import/channels` принимает CSV | integrator | M11 | `curl -F file=@channels.csv` |
| 7.7-02 | `POST /v1/import/channels` принимает XLSX | integrator | M11 | `curl -F file=@channels.xlsx` |
| 7.7-03 | Колонка `username` | integrator | M11 | тест |
| 7.7-04 | Либо ссылка `t.me/...` (в т.ч. `https://t.me/x`, `t.me/s/x`, `@x`) | integrator | M11 | тест |
| 7.7-05 | Импортированные каналы получают источник `committee` (запись через `collector.service`) | integrator | M11 | тест; `grep -rn "collector" kuzatuv/integrator/` — только `.service` |
| 7.7-06 | `POST /v1/import/blocklist` принимает CSV | integrator | M11 | curl |
| 7.7-07 | `POST /v1/import/blocklist` принимает XLSX | integrator | M11 | curl |
| 7.7-08 | Импорт блок-листа пишет домены со статусом `blocked` через `graph.service` | integrator | M11 | тест |
| 7.7-09 | `GET /v1/export/cases?from=&to=&format=xlsx` — дела за период, файл открывается openpyxl | integrator | M11 | curl + тест |
| 7.7-10 | `GET /v1/stats`: проверено постов | integrator | M11 | curl |
| 7.7-11 | `/v1/stats`: жёлтых | integrator | M11 | curl |
| 7.7-12 | `/v1/stats`: красных | integrator | M11 | curl |
| 7.7-13 | `/v1/stats`: подтверждено | integrator | M11 | curl |
| 7.7-14 | `/v1/stats`: заблокировано доменов | integrator | M11 | curl |
| 7.7-15 | `/v1/stats` — сводка по категориям (разбивка по категориям нарушений/признакам) | integrator | M11 | curl |
| 7.7-16 | Отчёт импорта: сколько строк принято | integrator | M11 | ответ API |
| 7.7-17 | Отчёт импорта: сколько отклонено и почему (причина по каждой строке) | integrator | M11 | тест с битой строкой |
| 7.7-18 | Приёмка: импорт файла со 110 каналами создаёт 110 записей | integrator | M11 | `pytest tests/integrator -k 110` |
| 7.7-19 | Приёмка: повторный импорт — 0 новых | integrator | M11 | тот же тест |
| 7.7-20 | Обработчик `domain.status_changed.v1` | integrator | M11 | handlers, зарегистрирован |
| 7.7-21 | Обработчики `case.confirmed.v1`, `case.dismissed.v1` | integrator | M11 | handlers, зарегистрированы |
| 7.7-22 | Обработчик `evidence.packed.v1` | integrator | M11 | handlers, зарегистрирован |
| 7.7-23 | Эндпоинты integrator требуют токен | integrator | M11 | curl без токена → 401 |
| 7.7-24 | Данные для stats/export берутся через `service.py` соседей, без чужих моделей и прямого SQL в чужие схемы | integrator | M11 | grep |

## Раздел 7.8 inference

| ID | Требование | Owner | Этап | Как проверить |
|---|---|---|---|---|
| 7.8-01 | `ocr(image) -> list[OcrWord]` (слово, уверенность, bbox) | inference | M9 | `kuzatuv/inference/service.py`; тест |
| 7.8-02 | OCR: Xattot (ONNX) — основной движок | inference | M9 | адаптер; тест на картинке с текстом (skip с причиной, если весов нет) |
| 7.8-03 | OCR: если Xattot не установлен — PaddleOCR | inference | M9 | тест выбора движка |
| 7.8-04 | OCR: если нет обоих — пустой список и предупреждение в лог | inference | M9 | тест с caplog: `[]` + WARNING |
| 7.8-05 | `pdq(image) -> (bits, quality)` — pdqhash, 256 бит | inference | M7 | тест: `len(bits)==256` |
| 7.8-06 | `clip(image) -> list[float]` — open_clip `ViT-B-32` | inference | M7 | код; тест длины 512 |
| 7.8-07 | CLIP pretrained = `laion2b_s34b_b79k` | inference | M7 | `grep -rn laion2b_s34b_b79k kuzatuv/inference/` |
| 7.8-08 | CLIP на CPU | inference | M7 | код: `device="cpu"` |
| 7.8-09 | CLIP батчи по 16 | inference | M7 | код/тест батч-функции |
| 7.8-10 | `minhash(text) -> bytes` — datasketch | inference | M7 | тест: тип bytes, детерминизм |
| 7.8-11 | Каждый результат пишет имя и версию модели (в возвращаемой структуре и/или в индексах/сигнале) | inference | M7 | тест: у результатов ocr/pdq/clip/minhash есть `model`, `version` |
| 7.8-12 | Веса скачиваются один раз при сборке образа (не в рантайме) | integration | M7 | `Dockerfile`: шаг загрузки весов open_clip (и OCR); контейнер работает без сети |
| 7.8-13 | Интерфейс как у будущего сервиса: остальные модули зовут inference только через порты/`inference.service`, не импортируют pdqhash/open_clip напрямую | inference | M7 | `grep -rnE "import (pdqhash\|open_clip\|datasketch\|paddleocr\|onnxruntime)" kuzatuv/` — только в `kuzatuv/inference/` |
| 7.8-14 | Реализации портов `OCR`, `ImageEmbedder`, `Hasher` из `core/ports.py` | inference | M7 | код |
| 7.8-15 | Тесты inference зелёные | inference | M7 | `pytest tests/inference -q` |
| 7.8-16 | Образ с инференсом реально собирается на машине демо (linux/arm64 и amd64): `docker build --build-arg WITH_ML=1 .` проходит; веса лежат в каталоге, доступном пользователю контейнера (`HF_HOME`), контейнер без сети отдаёт PDQ и CLIP | integration | M7 | `docker build --build-arg WITH_ML=1 -t k-ml . && docker run --rm --network none k-ml python -m kuzatuv.inference.download_weights --check --skip-ocr` → exit 0 |
| 7.8-17 | В образе с инференсом установлен хотя бы один рабочий OCR-движок (модели Xattot или запасной PaddleOCR): `ocr()` на баннере синтетики возвращает слова, а не `[]` | integration | M9 | в контейнере: `service.available()['ocr'] is True`; `pytest tests/inference -k ocr -m ml` без skip |
| 7.8-18 | Рамки слов OCR — в пикселях **исходной** картинки для каждого слова (а не «выпрямленной» копии): запасной PaddleOCR 3.x вызывается с `use_doc_orientation_classify=False, use_doc_unwarping=False` | inference | M9 | `tests/inference/test_ocr_banner_real.py` (и/или `tests/quality/test_ocr_banner.py`): IoU ≥ 0.5 с истинной рамкой и для `KAZINO`, и для `BONUS`/`200%` на `banner_ocr_kazino.jpg` |
| 7.8-19 | Запасной OCR работает без дополнительных переменных окружения с версией `paddleocr` из `uv.lock` (умолчание языка существует в 3.x) и не падает в контейнере, где ядер меньше 10 (`cpu_threads` ≤ числа ядер) | inference | M9 | `.venv/bin/pytest -q tests/quality tests/inference/test_ml.py -rs` без env — OCR-тесты не skip; в образе `WITH_ML=1` на linux/arm64 `service.available()['ocr'] is True` |
| 7.8-20 | `README.md` и `CHANGELOG.md` описывают фактическое состояние OCR в образе `WITH_ML=1`: после правок inference (cpu_threads, язык `ru`, без UVDoc) в образе linux/arm64 OCR работает; устаревшие фразы «OCR в таком образе отключается» убраны, исправления волны A (changelog.d/inference.md, changelog.d/collector.md) сведены в `CHANGELOG.md` | integration | M9 | `grep -n "Пока адаптер inference не передаёт\|до передачи .cpu_threads" README.md CHANGELOG.md` — пусто; `grep -n "syn_\|cpu_threads" CHANGELOG.md` — есть запись об исправлениях |

## Раздел 7.9 Фронтенд

| ID | Требование | Owner | Этап | Как проверить |
|---|---|---|---|---|
| 7.9-01 | `frontend/index.html` существует, построен на дизайн-системе прототипа (`urbanad-prototype.html`), адаптирован под Kuzatuv | frontend | M6 | файл; визуально |
| 7.9-02 | Генерация синтетики в браузере отсутствует; все данные — `fetch` к API | frontend | M6 | `grep -nE "makePosts\|Math\.random\|mock\|faker" frontend/index.html`; Network в браузере |
| 7.9-03 | Вкладка «Очередь» (`GET /v1/queue`): балл, статус, сработавшие признаки | frontend | M6 | браузер |
| 7.9-04 | Вкладка «Похожие» (`/v1/creative-groups/{id}`, `/v1/search/*`): та же кампания в N каналах | frontend | M7 | браузер |
| 7.9-05 | Вкладка «Профиль сети» (`/v1/clusters/{id}`): общие улики, уверенность, роли узлов, гипотезы | frontend | M6 | браузер |
| 7.9-06 | Вкладка «Сайты» (`/v1/domains`): статусы, зеркало заблокированного, кнопка выгрузки (`/v1/blocklist/export`) | frontend | M6 | браузер |
| 7.9-07 | Карточка дела с решением (`/v1/cases/{id}`): кнопки «Подтвердить» / «Отклонить» → `POST /v1/cases/{id}/decision` с обязательной причиной | frontend | M6 | браузер |
| 7.9-08 | Порядок вкладок по сценарию демо: Очередь → Похожие → Профиль сети → Сайты → Карточка с решением | frontend | M6 | браузер |
| 7.9-09 | В карточке фрагменты признаков подсвечены в тексте поста | frontend | M6 | браузер |
| 7.9-10 | Рядом с признаком — цитата статьи закона | frontend | M6 | браузер |
| 7.9-11 | Ссылка на lex.uz у цитаты | frontend | M6 | браузер |
| 7.9-12 | Скачивание пакета доказательств (`evidence.zip`) из карточки (с токеном — через fetch+blob, не голой ссылкой без заголовка) | frontend | M6 | браузер |
| 7.9-13 | Токен — в поле настроек | frontend | M6 | браузер |
| 7.9-14 | Токен хранится только в памяти страницы (нет `localStorage`/`sessionStorage`/cookie) | frontend | M6 | `grep -nE "localStorage\|sessionStorage\|document\.cookie" frontend/index.html` — пусто |
| 7.9-15 | Слово на баннере (OCR-признак) подсвечено рамкой по bbox поверх картинки | frontend | M9 | браузер на синтетическом посте с баннером |
| 7.9-16 | Скриншот лендинга показывается в карточке | frontend | M8 | браузер |
| 7.9-17 | Удалённый пост помечен в интерфейсе с интервалом удаления | frontend | M10 | браузер |
| 7.9-18 | Телефоны на экране только маской | frontend | M6 | браузер |
| 7.9-19 | Фронт доступен при `docker compose up` (раздаётся api или отдельным сервисом), CORS/путь настроены | integration | M6 | `curl :8000/` или описанный в README URL |
| 7.9-20 | Ошибки API (401, 5xx, пустая очередь) показываются по-русски, а не пустым экраном | frontend | M6 | браузер без токена |
| 7.9-21 | Экранирование данных постов при вставке в DOM (нет XSS через текст поста) | frontend | M6 | код: нет `innerHTML` с сырым текстом без escape; пост с `<script>` в синтетике/вручную |

---

## Раздел 8. Каталог событий

Схема = файл `contracts/events/<type>.json` (JSON Schema поля `data` + конверт CloudEvents). «Слушает» = обработчик в `kuzatuv/<module>/handlers.py`, зарегистрированный в `workers/pipeline.py`, с содержательной реакцией (не `pass`) и тестом.

| ID | Требование | Owner | Этап | Как проверить |
|---|---|---|---|---|
| 8-01 | `post.captured.v1`: публикует collector (и только он) | collector | M1 | `grep -rn "post.captured.v1" kuzatuv/` |
| 8-02 | `post.captured.v1` слушает smart_search | smart_search | M7 | handlers + регистрация |
| 8-03 | `post.captured.v1` слушает classificator | classificator | M3 | handlers + регистрация |
| 8-04 | `post.captured.v1` слушает graph | graph | M4 | handlers + регистрация |
| 8-05 | `post.edited.v1`: публикует collector | collector | M1 | grep |
| 8-06 | `post.edited.v1` слушает classificator | classificator | M3 | handlers |
| 8-07 | `post.deleted.v1`: публикует collector | collector | M10 | grep |
| 8-08 | `post.deleted.v1` слушает classificator | classificator | M10 | handlers |
| 8-09 | `post.deleted.v1` слушает cases | cases | M10 | handlers |
| 8-10 | `source.discovered.v1`: публикует smart_search | smart_search | M7 | grep |
| 8-11 | `source.discovered.v1`: публикует graph | graph | M4 | grep |
| 8-12 | `source.discovered.v1` слушает collector | collector | M7 | handlers |
| 8-13 | `creative.grouped.v1`: публикует smart_search | smart_search | M7 | grep |
| 8-14 | `creative.grouped.v1` слушает classificator | classificator | M7 | handlers |
| 8-15 | `creative.grouped.v1` слушает graph | graph | M7 | handlers |
| 8-16 | `rules.published.v1`: публикует knowledge | knowledge | M2 | grep |
| 8-17 | `rules.published.v1` слушает classificator | classificator | M3 | handlers |
| 8-18 | `ad.flagged.v1`: публикует classificator | classificator | M3 | grep |
| 8-19 | `ad.flagged.v1` слушает graph | graph | M4 | handlers |
| 8-20 | `ad.flagged.v1` слушает cases | cases | M5 | handlers |
| 8-21 | `cluster.updated.v1`: публикует graph | graph | M4 | grep |
| 8-22 | `cluster.updated.v1` слушает classificator | classificator | M4 | handlers |
| 8-23 | `network.found.v1`: публикует graph | graph | M4 | grep |
| 8-24 | `network.found.v1` слушает cases | cases | M5 | handlers |
| 8-25 | `domain.status_changed.v1`: публикует graph | graph | M4 | grep |
| 8-26 | `domain.status_changed.v1` слушает classificator | classificator | M4 | handlers |
| 8-27 | `domain.status_changed.v1` слушает integrator | integrator | M11 | handlers |
| 8-28 | `case.confirmed.v1`: публикует cases | cases | M5 | grep |
| 8-29 | `case.dismissed.v1`: публикует cases | cases | M5 | grep |
| 8-30 | `case.confirmed.v1` / `case.dismissed.v1` слушает classificator | classificator | M5 | handlers |
| 8-31 | `case.confirmed.v1` / `case.dismissed.v1` слушает integrator | integrator | M11 | handlers |
| 8-32 | `evidence.packed.v1`: публикует cases | cases | M5 | grep |
| 8-33 | `evidence.packed.v1` слушает integrator | integrator | M11 | handlers |
| 8-34 | 13 файлов схем в `contracts/events/` (по одному на каждое событие каталога) + `cloudevent.json`; все — валидные JSON Schema | integration | FIN | `ls contracts/events/ \| wc -l` ≥ 14; `python -c "import json,glob;[json.load(open(f)) for f in glob.glob('contracts/events/*.json')]"` |
| 8-35 | Нет событий вне каталога и нет публикаций «чужих» событий (модуль публикует только свои типы из таблицы) | integration | FIN | `grep -rnoE "\"[a-z_.]+\.v1\"" kuzatuv/` vs каталог |
| 8-36 | Пример из ТЗ валиден: `ad.flagged.v1` с `source="kuzatuv/classificator"`, `subject="post/daryo/139781"`, `data={post_id, signal_id, score, rule_set_version}` проходит схему | classificator | M3 | контракт-тест на примере из ТЗ |
| 8-37 | Тест-страж: множество зарегистрированных пар (событие, модуль-слушатель) в pipeline ⊇ таблицы раздела 8 | integration | FIN | `pytest tests/integration -k catalog` |
| 8-38 | Порядок обработчиков `post.captured.v1`: graph записывает улики поста (конечные домены после редиректов, промокод/бот) **до** расчёта сигнала classificator (порядок `smart_search → graph → classificator`), иначе `blocked_domain` по конечному домену и `shared_promo_or_bot` для нового поста не считаются | core | M4 | тест: пост со ссылкой-редиректом на уже заблокированный домен получает `blocked_domain` сразу после обработки `post.captured.v1`; третий канал с тем же промокодом получает `shared_promo_or_bot` |

## Раздел 9. Синтетика и демо

| ID | Требование | Owner | Этап | Как проверить |
|---|---|---|---|---|
| 9-01 | Генератор `data/synthetic/make_synthetic.py` существует и запускается детерминированно (фиксированный seed) | synthetic_sandbox | M4 | `python data/synthetic/make_synthetic.py` дважды → одинаковый результат |
| 9-02 | Каналы с именами `@syn_…` | synthetic_sandbox | M4 | вывод генератора; `pytest tests/synthetic` |
| 9-03 | Домены в зоне `.example` | synthetic_sandbox | M4 | тест |
| 9-04 | Телефоны `+998 90 000-00-xx` | synthetic_sandbox | M4 | тест |
| 9-05 | 3 сети | synthetic_sandbox | M4 | тест |
| 9-06 | У каждой сети свой ID Метрики | synthetic_sandbox | M4 | тест |
| 9-07 | У каждой сети свой промокод | synthetic_sandbox | M4 | тест |
| 9-08 | У каждой сети свой бот | synthetic_sandbox | M4 | тест |
| 9-09 | У каждой сети 2–3 варианта креатива: обрезка | synthetic_sandbox | M7 | тест: файлы картинок генерируются |
| 9-10 | Вариант креатива: водяной знак | synthetic_sandbox | M7 | тест |
| 9-11 | Вариант креатива: другой фон | synthetic_sandbox | M7 | тест |
| 9-12 | 10 шумовых каналов с обычными новостями | synthetic_sandbox | M4 | тест |
| 9-13 | В шуме есть легальная реклама с пометкой (`#reklama`) | synthetic_sandbox | M4 | тест |
| 9-14 | 1 заблокированный домен | synthetic_sandbox | M4 | тест |
| 9-15 | 1 его зеркало с тем же трекером | synthetic_sandbox | M4 | тест |
| 9-16 | Лендинги — статические HTML в контейнере `sandbox` (в т.ч. с JS-редиректом и трекерами) | synthetic_sandbox | M8 | `ls sandbox/`; `docker compose exec` curl лендинга |
| 9-17 | `make demo` загружает синтетику | integration | M5 | `make demo` |
| 9-18 | `make demo` прогоняет конвейер до опустошения outbox | integration | M5 | после `make demo`: `SELECT count(*) FROM core.outbox WHERE processed_at IS NULL AND attempts < 5` = 0; нет строк с `last_error` |
| 9-19 | `make demo` печатает ID дела с наибольшим баллом | integration | M5 | stdout |
| 9-20 | `make demo` идемпотентен (повторный запуск не плодит дубли и не падает) | integration | M5 | `make demo && make demo` |
| 9-21 | Синтетические посты проходят через настоящий конвейер (события `post.captured`), а не пишутся напрямую в таблицы сигналов/дел/кластеров | integration | M5 | `kuzatuv/demo.py` — запись только через `collector.service`/парсер |
| 9-22 | На демо с реальными данными — только публичное; цифры Комитета — с источником, свои — с размером выборки | integration | FIN H | needs_human: README/скрипт демо содержит это правило; отчёт качества печатает `n=` |
| 9-23 | Синтетика содержит пост с баннером, текст на котором виден только OCR (для M9) | synthetic_sandbox | M9 | тест |
| 9-24 | Синтетика содержит обфусцированный пост (`к@зино`) и пост с обещанием | synthetic_sandbox | M4 | тест |
| 9-25 | Синтетические каналы `syn_…` не опрашиваются настоящим краулером: после загрузки синтетики воркер collector не ходит на `t.me/s/syn_…`, не делает embed-перепроверок и проверок пропусков по ним (иначе реальный t.me отвечает «Post not found» и синтетика обрастает заглушками и `post.deleted.v1`) | synthetic_sandbox | M4 | после `load()`: `collector.service.channels_due`, `find_gaps`, `posts_due_for_recheck` не возвращают каналы/посты `syn_…`; тест в `tests/synthetic/test_load.py` |
| 9-26 | Канал с зарезервированным префиксом синтетики `syn_`, пришедший через `source.discovered.v1`, добавляется выключенным (`enabled=False`) — настоящий краулер не ходит на `t.me/s/syn_…` | collector | M4 | событие `source.discovered.v1` с `username=syn_profit_signals` → `collector.channels.enabled = false`; тест в `tests/collector/test_handlers.py` |
| 9-27 | В каждой из 3 сетей синтетики есть рекламный пост, который по сидам правил 7.4 получает `red` (≥ 60) без данных соседей (без `shared_promo_or_bot`, `blocked_domain`, `similar_to_confirmed`), — иначе `ad.flagged.v1` не публикуется и сеть не становится кластером в настоящем конвейере | synthetic_sandbox | M4 | `make demo`: `GET /v1/clusters` → 3 кластера; тест в `tests/synthetic` со скорингом по сидам |

## Раздел 10. Безопасность MVP

| ID | Требование | Owner | Этап | Как проверить |
|---|---|---|---|---|
| 10-01 | Все эндпоинты требуют токен: автоматический тест перебирает все маршруты `app.routes` и без токена получает 401 | integration | FIN | `pytest tests/integration -k auth_all_routes`; ручной: `curl /openapi.json` → цикл curl |
| 10-02 | Исключения — только `/health` и `/docs` (+ технические `/openapi.json`, статика фронта); `/health` = 200 без токена | integration | M0 | curl |
| 10-03 | `/docs` доступен без токена | integration | M0 | `curl -o /dev/null -w "%{http_code}" :8000/docs` = 200 |
| 10-04 | Решение по делу — только роль `inspector` | cases | M5 | см. 7.6-55, 7.6-56 |
| 10-05 | `sandbox` в отдельной docker-сети без доступа к `postgres` | integration | M8 | см. 5-08 |
| 10-06 | sandbox: без загрузок | synthetic_sandbox | M8 | см. 7.5-24 |
| 10-07 | sandbox: без форм | synthetic_sandbox | M8 | см. 7.5-25 |
| 10-08 | sandbox: общий таймаут 30 с на запрос | synthetic_sandbox | M8 | код + тест: зависающая страница → ответ/ошибка ≤ 30 с |
| 10-09 | Телефоны в графе — только HMAC | graph | M4 | см. 2-09, 7.5-10 |
| 10-10 | Маска телефона в API-ответах (все эндпоинты: clusters, cases, queue, search, posts-производные) | graph | M5 | после `make demo`: обход всех GET, `grep -E "998 ?90 ?000"` — только в `text_raw` поста |
| 10-11 | Файлы адресуются по SHA-256 | core | M0 | `LocalBlobStore`: путь = sha256 |
| 10-12 | Перезапись запрещена в `BlobStore` (существующий файл не открывается на запись; нет API delete/overwrite) | core | M0 | тест: подмена содержимого невозможна; `get` несуществующего/невалидного sha (path traversal `../`) → ошибка |
| 10-13 | Секреты только из env (нет токенов/секретов в коде, compose-файле вне `${VAR}`, фронте) | integration | FIN | `grep -rnE "change-me\|Bearer [A-Za-z0-9]{8,}" kuzatuv/ frontend/ docker-compose.yml` — только `.env.example`/тесты |
| 10-14 | `.env` в `.gitignore` | integration | M0 | `grep -n "^\.env$" .gitignore` |
| 10-15 | Логи без телефонов (нет логирования сырого текста улик-телефонов; есть тест с caplog) | integration | FIN | `grep -rnE "log(ger)?\.\w+\(.*(phone\|raw)" kuzatuv/`; после `make demo`: `docker compose logs \| grep -E "998[ -]?90"` — пусто |
| 10-16 | Логи без токенов (нет логирования заголовка Authorization / settings целиком; access-лог uvicorn не печатает токен) | integration | FIN | `grep -rnE "log.*(token\|authorization\|settings)" -i kuzatuv/`; `docker compose logs \| grep -i "change-me"` — пусто |
| 10-17 | `ruff` в `make test` | integration | M0 | `make -n test \| grep ruff` |
| 10-18 | `pip-audit` в `make test` | integration | M0 | `make -n test \| grep pip-audit`; `pip-audit` установлен в dev-зависимостях |
| 10-19 | Загрузка файлов (import, search/image) ограничена по размеру/типу, не исполняется, не пишется по имени от клиента | integrator | M11 | код + тест с некорректным файлом → 4xx, не 500 |
| 10-20 | Resolve ссылок (graph) не ходит во внутренние адреса (postgres, localhost, 169.254.*, приватные сети) — SSRF-защита для ссылок из постов | graph | M4 | тест: `http://postgres:5432`, `http://127.0.0.1` → отказ |

## Раздел 11. Тесты и критерии приёмки MVP

| ID | Требование | Owner | Этап | Как проверить |
|---|---|---|---|---|
| 11-01 | Юнит-тесты `normalize` | core | M0 | `pytest tests/core -k normalize` (см. 6.2-23) |
| 11-02 | Юнит-тесты регулярок улик (каждая из 7.5) | graph | M4 | `pytest tests/graph -k regex` |
| 11-03 | Юнит-тесты скоринга (все 3 примера из 7.4) | classificator | M3 | `pytest tests/classificator` |
| 11-04 | Юнит-тест noisy-OR | graph | M4 | `pytest tests/graph -k noisy` |
| 11-05 | Юнит-тест сходства картинок | smart_search | M7 | `pytest tests/smart_search` |
| 11-06 | Юнит-тест outbox (идемпотентность) | core | M0 | `pytest tests/core -k outbox` |
| 11-07 | Интеграционный тест: синтетика → `make demo` → в очереди есть дело `red` | integration | M5 | `pytest tests/integration -k demo` (на реальном Postgres) |
| 11-08 | Интеграционный: у этого дела есть кластер | integration | M5 | тот же тест: `cluster_id` не null, кластер отдаётся |
| 11-09 | Интеграционный: у дела/кластера есть зеркало (домен `mirror`) | integration | M5 | тот же тест |
| 11-10 | Интеграционный: у дела есть цитата закона | integration | M5 | тот же тест: в карточке непустые цитаты с url |
| 11-11 | Тесты работают с настоящим Postgres (pgvector, схемы, `FOR UPDATE SKIP LOCKED`), а не только с моками/SQLite; фикстуры в `tests/conftest.py` | core | M0 | `tests/conftest.py`; прогон `make test` |
| 11-12 | Тесты не ходят в интернет (t.me замокан respx) | collector | M1 | `make test` без сети |
| 11-13 | Нет фиктивных тестов: `assert True`, тест без assert, тотальный мок проверяемой функции, безусловный `skip`/`xfail` на обязательных критериях | integration | FIN | `grep -rnE "assert True\|pytest\.skip\|xfail\|@pytest\.mark\.skip" tests/`; ревью |
| 11-14 | Инструмент метрики качества: загрузка/формат разметки 100 реальных постов (файл-шаблон CSV: post_url/post_id, label) | integration | FIN | `scripts/` + `tests/quality/`: скрипт и шаблон существуют |
| 11-15 | Инструмент обеспечивает разметку **до** просмотра баллов (разметка вносится в файл/интерфейс, где балл не показан; выгрузка постов для разметки без score) | integration | FIN | скрипт экспорта выборки не содержит колонок score/status |
| 11-16 | Отчёт: `precision` для `red` | integration | FIN | запуск скрипта на тестовой разметке |
| 11-17 | Отчёт: `recall` для `red` | integration | FIN | то же |
| 11-18 | Отчёт: доля `yellow` | integration | FIN | то же |
| 11-19 | Отчёт показывает размер выборки (`n=`) | integration | FIN | то же |
| 11-20 | Юнит-тест самого отчёта метрик (на маленькой известной разметке precision/recall совпадают с ручным расчётом) | integration | FIN | `pytest tests/quality` |
| 11-21 | Ручная разметка 100 реальных постов выполнена и отчёт получен | integration | FIN H | needs_human: человек размечает 100 постов; артефакт — файл разметки + отчёт |
| 11-22 | `make test` включает все каталоги тестов (core, collector, knowledge, classificator, graph, cases, smart_search, inference, integrator, synthetic, sandbox, integration, quality) | integration | FIN | `.venv/bin/pytest -q --co \| tail -1`; нет исключённых каталогов в `pyproject.toml` |
| 11-23 | Интеграционный тест полного конвейера со **всеми** готовыми модулями (реестр `build_registry(strict=True)`, без эмуляции `ad.flagged.v1`/`creative.grouped.v1`): синтетика → collector → smart_search → classificator → graph → ровно 3 кластера, зеркало, события без ошибок, повторный прогон без новых строк | integration | M4 | `pytest tests/integration -k pipeline` |

## Раздел 12. Открытые вопросы к ментору

Ответы даёт человек (needs_human). Проверяется, что вопрос не блокирует работу и в коде выбран простой вариант с `# TODO(вопрос):`.

| ID | Требование | Owner | Этап | Как проверить |
|---|---|---|---|---|
| 12-01 | Вопрос 1 (список заблокированных сайтов Комитета): готов импорт `POST /v1/import/blocklist` и сид-файл-заглушка; ответ ментора | integrator | FIN H | needs_human; см. 7.7-06..08, 7.5-106 |
| 12-02 | Вопрос 2 (пропуск vs ложная тревога): пороги 30/60 конфигурируемы без правки кода (`rule_sets.thresholds`, env) | knowledge | FIN H | needs_human; см. 7.4-37 |
| 12-03 | Вопрос 3 (маскированные телефоны в графе): показ маски отключаем одним местом в коде/настройкой; `TODO(вопрос)` оставлен | graph | FIN H | needs_human; `grep -rn "TODO(вопрос)" kuzatuv/graph/` |
| 12-04 | Вопрос 4 (формат запроса на блокировку и пакета доказательств): шаблоны вынесены в `data/seeds/requests/`, формат акта изолирован в одном модуле | graph | FIN H | needs_human; см. 7.5-91 |
| 12-05 | Вопрос 5 (система дел Комитета, вебхуки после MVP): вебхуки не реализуются; события `case.*`, `evidence.packed` доходят до integrator | integrator | FIN H | needs_human; см. 7.7-21, 7.7-22 |
| 12-06 | Список открытых вопросов и принятых временных решений зафиксирован в README/NOTES для человека | integration | FIN | `grep -n "Открытые вопросы\|ментор" README.md` |

## Раздел 13. Порядок работ — критерии «Готово, когда»

| ID | Требование | Owner | Этап | Как проверить |
|---|---|---|---|---|
| 13-01 | M0 (P0): скелет репозитория, docker-compose, Alembic, `core/` (config, db, events/outbox, blob, security, text) | core | M0 | разделы 4, 5, 6 |
| 13-02 | M0 готово: `make up` зелёный | integration | M0 | `make up`; `docker compose ps` |
| 13-03 | M0 готово: `make test` зелёный | integration | M0 | `make test` |
| 13-04 | M0 готово: тест outbox проходит | core | M0 | `pytest tests/core -k outbox` |
| 13-05 | M1 (P0) готово: фикстура Daryo парсится | collector | M1 | `pytest tests/collector -k daryo` |
| 13-06 | M1 готово: 50 реальных каналов опрашиваются без дублей (прогон воркера по сиду ≥ 50 каналов дважды; счётчик постов не растёт от повторного опроса тех же сообщений) | collector | M1 | поднять стек, `make seed`, дождаться 2 циклов; `SELECT channel_id, message_id, count(*) … HAVING count(*)>1` = 0; `SELECT count(*) FROM collector.channels WHERE last_polled_at IS NOT NULL` ≥ 50. Требует сети |
| 13-07 | M2 (P0) готово: активный набор правил отдаётся по API | knowledge | M2 | `curl /v1/rule-sets/active` |
| 13-08 | M3 (P0) готово: примеры из 7.4 дают ожидаемые баллы | classificator | M3 | 7.4-67..69 |
| 13-09 | M4 (P0) готово: синтетика даёт 3 кластера и зеркало | graph | M4 | 7.5-103, 7.5-105 |
| 13-10 | M4: экспорт блок-листа работает | graph | M4 | 7.5-101, 7.5-102 |
| 13-11 | M5 (P0) готово: сценарий демо проходит на синтетике (очередь → карточка с цитатами → решение → ZIP) | cases | M5 | `make demo` + `tests/integration` e2e: queue → case → decision → evidence.zip |
| 13-12 | M6 (P0) готово: все 4 вкладки демо работают во фронте на данных API (Очередь, Похожие, Профиль сети, Сайты) + карточка | frontend | M6 | браузер после `make demo`: нет ошибок в консоли, данные из API |
| 13-13 | M7 (P1) готово: тест похожих креативов проходит | smart_search | M7 | 7.2-29..32 |
| 13-14 | M8 (P1) готово: скриншот лендинга есть в карточке | graph | M8 | после `make demo`: `curl /v1/cases/{id}` содержит `screenshot_sha256`, blob существует; фронт показывает |
| 13-15 | M9 (P1) готово: слово на баннере подсвечено рамкой (OCR → признак с bbox → рамка во фронте) | frontend | M9 | 7.4-03, 7.4-49, 7.9-15 |
| 13-16 | M10 (P1) готово: удалённый пост помечен с интервалом (`deleted_from`/`deleted_to`, виден в API и фронте) | collector | M10 | 7.1-57, 7.1-62, 7.9-17 |
| 13-17 | M11 (P2) готово: импорт 110 каналов работает | integrator | M11 | 7.7-18, 7.7-19 |
| 13-18 | M12 (P2) готово: отчёт с новыми весами-черновиками | classificator | M12 | 7.4-62..66 |
| 13-19 | Запись в `CHANGELOG.md` для M0 | integration | M0 | CHANGELOG |
| 13-20 | Запись в `CHANGELOG.md` для M1 | integration | M1 | CHANGELOG |
| 13-21 | Запись в `CHANGELOG.md` для M2 | integration | M2 | CHANGELOG |
| 13-22 | Запись в `CHANGELOG.md` для M3 | integration | M3 | CHANGELOG |
| 13-23 | Запись в `CHANGELOG.md` для M4 | integration | M4 | CHANGELOG |
| 13-24 | Запись в `CHANGELOG.md` для M5 | integration | M5 | CHANGELOG |
| 13-25 | Запись в `CHANGELOG.md` для M6 | integration | M6 | CHANGELOG |
| 13-26 | Запись в `CHANGELOG.md` для M7 | integration | M7 | CHANGELOG |
| 13-27 | Запись в `CHANGELOG.md` для M8 | integration | M8 | CHANGELOG |
| 13-28 | Запись в `CHANGELOG.md` для M9 | integration | M9 | CHANGELOG |
| 13-29 | Запись в `CHANGELOG.md` для M10 | integration | M10 | CHANGELOG |
| 13-30 | Запись в `CHANGELOG.md` для M11 | integration | M11 | CHANGELOG |
| 13-31 | Запись в `CHANGELOG.md` для M12 | integration | M12 | CHANGELOG |
| 13-32 | README: как поднять с нуля, прогнать демо, открыть фронт, где токены | integration | FIN | `README.md` |
| 13-33 | Не реализовано то, что отнесено «после code freeze»: Keycloak/OneID, MinIO Object Lock, RabbitMQ, вебхуки с HMAC, E-IMZO, МИП, MLflow, дообучение OCR, Instagram | integration | FIN | grep (см. 1-12..1-16) |

---

## Пункты, требующие человека (needs_human)

Не считаются пробелом, если инструменты готовы:

- **7.3-54** — ручная сверка текстов статей и URL на lex.uz.
- **9-22** — правило показа реальных данных на демо (только публичное, цифры с источником/выборкой).
- **11-21** — ручная разметка 100 реальных постов до просмотра баллов (инструменты: 11-14..11-20).
- **12-01..12-05** — ответы ментора на открытые вопросы.
- **13-06** — прогон по 50 реальным каналам требует доступа в интернет к `t.me` (проверяется прогоном, если сеть есть; иначе — человеком).

## Сводка

Всего пунктов: **837**.

| Этап | Пунктов | | Owner | Пунктов |
|---|---|---|---|---|
| M0 | 118 | | graph | 133 |
| M1 | 85 | | integration | 120 |
| M2 | 65 | | classificator | 101 |
| M3 | 75 | | collector | 99 |
| M4 | 145 | | core | 81 |
| M5 | 86 | | cases | 75 |
| M6 | 26 | | knowledge | 66 |
| M7 | 81 | | smart_search | 44 |
| M8 | 23 | | integrator | 33 |
| M9 | 18 | | frontend | 30 |
| M10 | 21 | | synthetic_sandbox | 31 |
| M11 | 32 | | inference | 24 |
| M12 | 8 | | | |
| FIN | 54 | | | |
