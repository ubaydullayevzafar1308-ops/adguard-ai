# synthetic_sandbox — заметки

Раздел 9 (синтетика), этап M8 (песочница Playwright), разделы 5 и 10 (sandbox). Пути: `data/synthetic/**`,
`sandbox/**`, `tests/synthetic/**`, `tests/sandbox/**`. Python-пакета `kuzatuv/synthetic_sandbox` нет — только
этот файл (в `core.modules.NON_MODULE_PACKAGES`).

## Что сделано

| Пункт ТЗ | Где |
|---|---|
| 9: генератор, детерминированный (seed) | `data/synthetic/make_synthetic.py` (`--check` сверяет сохранённые файлы), формат — `data/synthetic/README.md` |
| 9: `@syn_…`, `.example`, `+998 90 000-00-xx`, 3 сети (свои Метрика/промокод/бот/домен-лендинг), креативы (оригинал/обрезка/водяной знак/другой фон/пережатие), 10 шумовых каналов с легальной рекламой `#reklama`, 1 заблокированный домен + зеркало с тем же трекером, JS-редирект, роль intermediary | генератор → `data/synthetic/out/` (manifest.json, pages, images, blocklist.csv, channels.csv) |
| 7.4: посты-примеры (а) 95/red, (б) 20/green, (в) `к@зино`; 9-23 баннер для OCR; 9-24 обещание | `manifest.scenarios` |
| 7.5 п. 1 / 13 M4: затравка `ad.flagged.v1` в каждой из 3 сетей → 3 кластера на настоящем конвейере | реклама сетей red без соседей (A 60, B 70, C 65), `manifest.expected_clusters[].seed_*`; `tests/synthetic/test_network_signals.py`, `tests/synthetic/test_pipeline_clusters.py` |
| 9: лендинги — статические HTML в контейнере sandbox | `sandbox/landings/<домен>/…` (генерирует генератор) |
| `make demo`: `async def load(session)` | `make_synthetic.load` — через `collector.service.add_channel/ingest_page_html` и `graph.service.import_blocked_domains` |
| 7.5/10/M8: песочница Playwright, `/health`, `POST /render`, ждать до 10 с, без загрузок и форм, жёсткий таймаут 30 с, `*.example` через перехват запросов | `sandbox/Dockerfile`, `sandbox/sandbox_service/*`, контракт для клиента graph — `sandbox/README.md` |

Событий модуль не публикует (контрактов в `contracts/events/` нет).

## Решения и допущения

* Картинки постов встроены в страницы t.me/s как `data:image/jpeg;base64` (collector это поддерживает) —
  `make demo` работает без сети.
* «Ждать 10 с» (7.5): по умолчанию песочница ждёт ровно 10 с (`idle_seconds = wait_seconds = 10`), поэтому
  отложенный JS-редирект ловится (~10 с на лендинг). Досрочный выход — только если клиент явно передал
  `idle_seconds` меньше `wait_seconds` (страница загружена и N секунд нет переходов главного фрейма).
* Синтетические каналы `@syn_…` загружаются `load()` **отключёнными** (`enabled=False`; уже существующий
  включённый `syn_…` отключается через `collector.service.update_channel`): их нет в Telegram, и настоящий
  краулер не должен их опрашивать, проверять пропуски и перепроверять посты (иначе заглушки и `post.deleted.v1`).
* Счётчики аналитики (Метрика/GA/FB) в песочнице не загружаются: трекеры извлекаются из HTML; исполнять их и
  слать данные чужим системам не нужно (`SANDBOX_BLOCK_TRACKERS=0` — включить).
* Внутренние адреса (localhost, частные IP, однословные имена docker) песочница не открывает — защита от SSRF
  во внутренние сервисы. `# TODO(вопрос)`: DNS-имена, которые резолвятся в частные IP, не проверяются (MVP).
* Обрезка креатива — 4% слева и справа: при более сильной обрезке PDQ-часть формулы 7.2 падает и пара
  «оригинал / обрезка» даёт < 88 (измерено: 6% → 84–86). Сейчас «одна кампания» 91.9–98.7, разные 35–49.
* Затравка кластеров (7.5 п. 1, аудит G-26): реклама КАЖДОЙ сети — red по сидам 7.4 без данных соседей
  (A 60 = запрещённая тема + без пометки; B 70 = обещание + кредит без предупреждения + маскировка `kr<е>dit` +
  без пометки; C 65 = БАД со скидкой + обещание `d<а>volaydi` + маскировка + без пометки). Раньше B = 55, C = 45
  (yellow, red держался только на `shared_promo_or_bot`) → `ad.flagged.v1` был только по сети A и на настоящем
  конвейере получался 1 кластер. Ожидания — `manifest.expected_clusters[].seed_*`, `posts[].expected`; проверка —
  `tests/synthetic/test_network_signals.py` (настоящий `classificator.scoring` на сидах knowledge) и
  `tests/synthetic/test_pipeline_clusters.py` (collector → classificator → graph из outbox, 3 кластера без ручных
  флагов). `generator_version` = 2.
* Сценарий 7.4(а) = 95 только после подтверждения дела по посту `A-w1-syn_kino_tv` (креатив A original):
  признак `similar_to_confirmed` требует подтверждённого дела.

## Нужно от других

* **integration**:
  * `make demo` сейчас запускается в контейнере `api` (`docker compose run --rm api python -m kuzatuv.demo`), а
    `kuzatuv/demo.py` прогоняет конвейер (`drain`) в этом же процессе. `api` не в сети `sandbox` → обработчики
    graph не достучатся до песочницы, скриншотов лендингов (13-14) после `make demo` не будет. Варианты:
    запускать demo в `worker-pipeline` (`docker compose run --rm worker-pipeline python -m kuzatuv.demo`) или
    в demo только загружать синтетику и ждать, пока outbox опустошит `worker-pipeline`.
  * `docker-compose.yml` менять не требуется: `build: ./sandbox`, `expose: 8100`, сеть `sandbox`, healthcheck
    `python -c urllib…` работают с новым образом (проверено). По желанию: `init: true` (Chromium порождает
    дочерние процессы) и `environment: SANDBOX_HARD_TIMEOUT=30`.
  * `CHANGELOG.md`: фрагмент `changelog.d/synthetic_sandbox.md`.
  * `make test`: каталоги `tests/synthetic`, `tests/sandbox` подхватываются автоматически (`testpaths=tests`).
    `tests/sandbox/test_live.py` (integration) требует `KUZATUV_SANDBOX_LIVE_URL`, иначе пропускается.
  * `.dockerignore` корня исключает `sandbox` — правильно (у песочницы свой контекст сборки `./sandbox`).
  * `data/synthetic/out/` (≈3 МБ) и `sandbox/landings/` хранятся в git — нужны образам без запуска генератора.
  * Пересобрать песочницу в общем стеке: `docker compose up -d --build sandbox` — умолчание `idle_seconds`
    стало 10 (запущенный `kuzatuv-sandbox-1` собран со старым кодом, где было 3 с). Проверено на отдельном
    образе (порт 127.0.0.1:18100): `tests/sandbox -m integration` — 10 passed.
* **collector** (handlers, `source.discovered.v1`): в синтетике есть обнаруживаемый канал
  `@syn_profit_signals` (`DISCOVERABLE_CHANNEL`, сценарий раздела 8) — его нет в `load()`, он появляется через
  `source.discovered.v1` и `add_channel(..., source="discovered")` с `enabled=True`, т. е. настоящий краулер
  пойдёт на `t.me/s/syn_profit_signals`. Просьба: каналы с префиксом `syn_` (зарезервирован синтетикой, раздел 9)
  добавлять из `on_source_discovered` с `enabled=False`. `# TODO(вопрос)`: или считать это допустимым (у канала
  нет постов → пропусков/перепроверок не будет, только безвредный опрос пустой страницы).
* **graph** (клиент песочницы, 7.5-19, 7.5-26): контракт — `sandbox/README.md`. По умолчанию `POST /render`
  длится ~10 с (ждём ровно 10 с) — таймаут httpx клиента ставить ≥ 35 с (жёсткий таймаут песочницы 30 с);
  `idle_seconds` не передавать (или передавать 10), иначе отложенный JS-редирект можно пропустить. Синтетические домены `*.example`
  не резолвятся из pipeline: ошибка httpx (DNS) должна считаться «пустой лендинг» → запрос в песочницу.
  Скриншот: `base64.b64decode(screenshot_png_b64)` → BlobStore → `domains.screenshot_sha256`. Цепочка —
  `redirect_chain`, финальный домен — из `final_url`. Ожидаемые кластеры/зеркало — `manifest.expected_clusters`,
  `manifest.mirrors`; meta refresh посредника (`adhub.example/go/<бренд>/`) тоже ведёт в песочницу.
* **knowledge** (словари): чтобы сценарии сработали, в словарях должны быть термины синтетики: `gambling` —
  `kazino`/`казино`; `promises` — `kafolatlangan daromad`, `гарантированный доход`; `supplements` — `vitamin`,
  `витамин`, `BAD`/`БАД`; `discount` — `chegirma`, `скидка`.
* **graph** (тест `tests/graph/test_synthetic.py`): ручная публикация `ad.flagged.v1` для B и C больше не
  нужна — с синтетикой v2 их публикует classificator (см. `tests/synthetic/test_pipeline_clusters.py`). Тест можно
  оставить как есть (он изолирует graph), это не ошибка.
* **classificator / cases**: ожидания — `manifest.scenarios` (tz74_a/b/c, ocr_banner, promise,
  supplement_discount). Для tz74_a: подтвердить дело по `A-w1-syn_kino_tv`, затем пересчёт `tz74_a` → 95/red.
* **smart_search**: пары для приёмки 7.2 — `manifest.creative_pairs` (`same` ≥ 88, `different` < 72), файлы —
  `data/synthetic/out/images/`.

## Зависимости

Новых в `pyproject.toml` нет. Генератор — Pillow; тесты — selectolax (lexbor), httpx, FastAPI TestClient;
ML-тест сходства (маркер `ml`) использует уже установленные inference-пакеты `pdqhash`, `torch`, `open_clip`.
Образ песочницы: `mcr.microsoft.com/playwright/python:v1.55.0-noble` (Playwright + Chromium) +
`sandbox/requirements.txt` (fastapi 0.165.0, pydantic 2.14.4, uvicorn 0.55.0 — те же версии, что в `.venv`).
