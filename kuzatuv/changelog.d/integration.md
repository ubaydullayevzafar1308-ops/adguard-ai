## M0 — integration (временно ведёт core)

- `pyproject.toml`, `uv.lock`, `Dockerfile`, `.dockerignore`, `docker-compose.yml`, `.env.example`, `Makefile`,
  `alembic.ini`, `migrations/env.py`, `migrations/script.py.mako`.
- `kuzatuv/api/main.py` (/health, /docs, автоподключение роутеров с токеном), `kuzatuv/workers/pipeline.py`,
  `kuzatuv/seed.py`, `kuzatuv/demo.py` (каркас).
- `contracts/events/cloudevent.json`; `tests/integration/`: все маршруты требуют токен, контракты событий,
  подписки раздела 8.
- Временная заглушка `sandbox/` (только /health) до этапа M8.

## Исправления по проверке Fable (3-07/4-25, 5-20)

- `migrations/env.py`: фильтр `include_object` — autogenerate с `-x module=<m>` кладёт в ревизию только
  таблицы схемы `<m>` (и их колонки/индексы/ограничения); без фильтра — только схемы `ALL_SCHEMAS`.
  Исправлен docstring: `-x` ставится до подкоманды. Тест `tests/integration/test_alembic_autogenerate.py`.
- `docker-compose.yml`: `env_file: .env (required: false)` у api/воркеров/migrate + сквозные необязательные
  переменные (LOG_LEVEL, DB_ECHO, DB_POOL_SIZE, OUTBOX_*, KUZATUV_MODULES, KUZATUV_DISCOVERY_STRICT,
  CORS_ORIGINS). Тест `tests/integration/test_compose_env.py`.
- Dockerfile собирается из чистого клона без `data/` (опциональное копирование через bind-mount); `data/seeds/.gitkeep`.
- Контракт-тест: `contracts/events/<type>.json` сверяется с таблицей CONVENTIONS §4.3 (required и типы).

## Исправления по проверке Fable (7.8, раздел 3 OCR, CHANGELOG)

- Образ `WITH_ML=1` собирается на linux/arm64: `build-essential` на время установки зависимостей; веса — один
  раз при сборке в `/opt/models` (`HF_HOME`, `XATTOT_MODEL_DIR`, `PADDLE_PDX_CACHE_HOME`), права для `kuzatuv`,
  `HF_HUB_OFFLINE=1`; сборка проверяет загрузку без сети и доступность OCR.
- extra `ocr` (PaddleOCR 3.x + paddlepaddle 3.2.x) — запасной OCR раздела 3 в образе с инференсом.
- `make demo` в `worker-pipeline`; sandbox `init: true`; `alembic check` грузит модели; `.env.example` —
  переменные inference; README — демо с `WITH_ML=0` (по умолчанию) и `WITH_ML=1`; CHANGELOG сведён по этапам.
- README/CHANGELOG: фактическое состояние OCR в образе `WITH_ML=1` (работает на linux/arm64; `KUZATUV_OCR_THREADS` необязательна), команды проверки без сети через `docker run --network none`; запись об исправлениях inference/collector; образ пересобран.

## Исправления по проверке Fable (G-28, G-29 — ворота волны B)

- `tests/integration/test_pipeline_synthetic.py`: синтетика через все готовые модули сразу (`build_registry(strict=True)`,
  без ручных `ad.flagged.v1`/`creative.grouped.v1`) — 0 ошибок, ровно 3 кластера = сети manifest, шум вне
  кластеров, зеркало, red в каждой сети, сценарии 7.4, повторный прогон и повторная доставка без дублей; пост с
  редиректом на заблокированный домен → `blocked_domain` на `post.captured.v1`; `run_demo()` (`make demo`);
  вариант с настоящими моделями — маркер `ml`. Сайты/песочница — respx, inference без весов — признаки из manifest.
- `CHANGELOG.md`: записи M3, M4, M7 (smart_search), M9 (classificator), M12 и волны B; `.env.example` —
  необязательные переменные модулей (+ тест `test_env_example_covers_module_env_vars`); README; докстринг `demo.py`.
- Основной стек пересобран (`make up`): применены `classificator_0001`, `smart_search_0001`, `graph_0001`; `make seed`.

## Переход на реальные данные (3 декабря 2026)

- Картинка поста распознаётся один раз, а не до трёх; страницы уже проверенных сайтов не открываются в песочнице повторно.
- Решения инспектора и новые сети обрабатываются раньше очереди постов (`core.events`, порядок по id внутри группы).
- Телефоны в карточке дела и в `/v1/posts` показываются маской, в том числе без кода страны.
- `telegra.ph` и ссылки `tg://` больше не связывают каналы и не попадают в письма о блокировке.
- После подтверждения нарушения карточка показывает шаги «Что дальше»: пакет, письма, блокировка, похожие посты.
- Синтетика сокращена до трёх дел с меткой «Демо»; копия базы до этого — `backups/`.
- Второй `worker-pipeline` запускать нельзя: обработчики блокируют друг друга в БД.
