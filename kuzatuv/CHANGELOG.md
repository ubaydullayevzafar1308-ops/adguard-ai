# Журнал изменений

Записи по этапам раздела 13 ТЗ. Фрагменты модулей — в `changelog.d/<зона>.md`, сюда их сводит интеграция
(подробности, числа и списки тестов — во фрагментах).

## Волна B — интеграция classificator + smart_search + graph на синтетике (3 декабря 2026)

- Сквозной тест конвейера `tests/integration/test_pipeline_synthetic.py` (раздел 11): сиды knowledge/graph →
  `make_synthetic.load` → потребитель outbox с реестром всех модулей (`build_registry(strict=True)`) до
  опустошения; `ad.flagged.v1` и `creative.grouped.v1` публикуют сами classificator и smart_search. Проверяется:
  0 ошибок и 0 пропущенных событий, ровно 3 кластера = 3 сети manifest, шум вне кластеров, зеркало
  `luckyspin-win.example`, красный сигнал в каждой сети, роли operator/intermediary, сценарии 7.4 (20/green,
  маскировка, OCR баннера с bbox, обещание, БАД со скидкой, легальная реклама с `#reklama`), повторная загрузка и
  повторная доставка не добавляют сигналов, кластеров и событий; пост с редиректом (meta refresh) на
  заблокированный домен получает `blocked_domain` уже в сигнале `post.captured.v1`. Сайты и песочница — respx;
  без весов inference признаки картинок берутся из manifest, с весами — тот же прогон под маркером `ml`.
- Исправления по проверке Fable: синтетика v2 — реклама всех трёх сетей red по сидам 7.4, поэтому graph строит
  3 кластера на настоящем конвейере (G-26); `MODULE_ORDER`: smart_search и graph раньше classificator — сигнал
  на `post.captured.v1` видит конечные домены после редиректов и промокоды/боты в 3+ каналах (G-27);
  словарь `gambling`: вместо многозначного `tikish` — словосочетания (`pul tikish`, `stavka tikish`, …).
- `.env.example`: необязательные переменные модулей — `CLASSIFICATOR_RESCORE_ON_PUBLISH` (`all`|`queue`|`none`),
  `CLASSIFICATOR_RESCORE_LIMIT`, `KUZATUV_GRAPH_OCR`, `KUZATUV_GRAPH_LINK_RECHECK_HOURS`, пути сидов и шаблонов;
  тест покрытия всех переменных окружения модулей. Основной стек пересобран (`make up`): миграции classificator,
  smart_search, graph применены.

## M12 — classificator: пересчёт весов по разметке (3 декабря 2026)

- `python -m kuzatuv.classificator.recalibrate`: логистическая регрессия (scikit-learn) по меткам инспекторов на
  бинарных признаках сигналов; коэффициенты → шкала весов 0–40; новые веса — черновики правил в knowledge (не
  автозамена, утверждает admin), отчёт со старыми и новыми весами.

## M9 (classificator) — признаки по тексту на картинке с bbox (3 декабря 2026)

- OCR картинок поста через `inference.service.ocr` (кэш `classificator.ocr_cache` по SHA-256); признак по слову на
  баннере — `source: "ocr"`, `bbox` в пикселях картинки, `media_sha256`. Проверено на синтетическом баннере
  (`KAZINO BONUS 200%`) с настоящим PaddleOCR (маркер `ml`).

## M7 (smart_search) — PDQ + CLIP + MinHash, группы креативов, `source.discovered` (3 декабря 2026)

- Таблицы `smart_search.*` (`smart_search_0001`): `image_index` (PDQ `bit(256)`, CLIP `vector(512)` + HNSW),
  `text_index` (MinHash + LSH-корзины), `creative_groups`, `creative_group_members`; служебные `matches`,
  `case_decisions`, `discovered_sources`.
- Обработчик `post.captured.v1`: PDQ, CLIP, OCR каждой картинки, MinHash текста; кандидаты pgvector top-50,
  `0.35×PDQ + 0.65×CLIP` (%): ≥ 88 — та же кампания, 72–88 — «вероятно та же»; текст — Jaccard ≥ 0.8.
  Группа (создать/добавить/слить) + `creative.grouped.v1`; каналы из ссылок/упоминаний группы, которых нет в
  collector → `source.discovered.v1`. Подписка на `case.confirmed/dismissed.v1` → `max_similarity_to_confirmed`.
- API: `POST /v1/search/image`, `GET /v1/search/text`, `GET /v1/search/similar/{post_id}`, `GET /v1/creative-groups`.
  Приёмка 7.2 на реальных моделях (`ml`): варианты креатива 92.9–98.7, разные 39.5–53.6.

## M4 — graph: улики, домены и редиректы, кластеры, noisy-OR, зеркала, экспорт (3 декабря 2026)

- Таблицы `graph.nodes` (9 типов 7.5), `edges`, `clusters`, `cluster_members`, `requests`, `domains`,
  `link_resolutions` (`graph_0001`). Улики по регуляркам 7.5 (бот, телефон — только `hash_phone`, промокод,
  Метрика, GA/GTM, FB Pixel) из ссылок, текста, OCR и HTML лендинга.
- Редиректы httpx (таймаут 10 с, цепочка), пустой лендинг / JS-редирект / meta refresh → песочница
  `POST /render`, скриншот в BlobStore; SSRF-защита на каждом шаге.
- BFS (≤ 3 шага, ≤ 500 узлов), union-find по домену/трекеру + Louvain, noisy-OR (Метрика + промокод + бот =
  0.90), роли, первоисточник (PageRank), гипотезы operator/intermediary/coincidence; зеркала по общему трекеру
  с заблокированным, `blocked_but_active`; черновики официальных запросов (telegram/registrar/hosting/payment).
- События `cluster.updated.v1`, `network.found.v1`, `domain.status_changed.v1`, `source.discovered.v1`.
- API кластеров, доменов, `GET /v1/blocklist/export?format=csv|xlsx`, запросов, улик поста; сид заблокированных
  доменов. Приёмка: синтетика даёт ровно 3 кластера и зеркало, пары каналов ≥ 0.90.

## M3 — classificator: скоринг без LLM (раздел 7.4, 3 декабря 2026)

- Таблицы `classificator.signals` (балл 0–100, green/yellow/red, `rule_set_version`, признаки
  `{code, weight, rule_id, fragment, source, bbox?}`, `recomputed_from`), `labels`, `ocr_cache` (`classificator_0001`).
- 9 признаков таблицы 7.4 по `core.text.normalize` + rapidfuzz `partial_ratio ≥ 90`; веса и пороги — только из
  активного rule_set knowledge; `score = min(100, Σ)`.
- Пересчёт на `post.captured/edited/deleted`, `creative.grouped`, `cluster.updated`, `domain.status_changed`,
  `rules.published`, `case.confirmed/dismissed`; сигналы неизменяемы; red → `ad.flagged.v1`.
- API сигналов и меток. Приёмка 7.4: 95/red, 20/green, `к@зино` → forbidden_topic + obfuscation; новый набор
  правил меняет баллы, старые сигналы сохраняют версию.

## Исправления по проверке: OCR в образе, синтетические каналы (inference, collector, 3 декабря 2026)

- inference: PaddleOCR 3.x без UVDoc и классификатора ориентации документа — рамки слов в пикселях исходной
  картинки (на баннере синтетики IoU ≥ 0.5 для KAZINO, BONUS, 200%); `cpu_threads = min(ядер, 8)` (env
  `KUZATUV_OCR_THREADS`, не больше `OMP_NUM_THREADS`) — OCR в Docker linux/arm64 больше не падает с SIGSEGV;
  язык по умолчанию `ru` (`cyrillic` → `ru`); в причине отказа OCR-движка — текст исключения.
- Образ с `WITH_ML=1` пересобран: проверка сборки `scripts/check_inference.py` распознаёт баннер
  (`KAZINO BONUS 200%`), `paddleocr` остаётся в образе; `--require-ocr` без сети — код 0.
- collector: каналы `syn_…`, найденные через `source.discovered.v1`, добавляются отключёнными и не опрашиваются
  на t.me (9-26); картинки с хоста t.me не качаются в обход общего лимита `TME_MAX_RPM`.
- `.env.example`: необязательная `KUZATUV_OCR_THREADS`.

## Инфраструктура: CPU-инференс в образе, запасной OCR (3 декабря 2026)

- `Dockerfile`: при `WITH_ML=1` на время установки зависимостей ставится `build-essential` (g++: у `pdqhash`
  нет колеса для linux/arm64), после — удаляется; рантайм-библиотеки `libgl1`, `libglib2.0-0`, `libgomp1`.
- Веса скачиваются один раз при сборке (`python -m kuzatuv.inference.download_weights`) в `/opt/models`
  (`HF_HOME=/opt/models/hf`, `XATTOT_MODEL_DIR=/opt/models/xattot`, `PADDLE_PDX_CACHE_HOME=/opt/models/paddlex`),
  права `a+rX` для пользователя `kuzatuv`, затем `HF_HUB_OFFLINE=1`. `scripts/check_inference.py` при сборке:
  PDQ/CLIP/MinHash без сети (иначе сборка падает) и реальный OCR баннера в отдельном процессе (сломанный движок
  удаляется — штатная деградация 7.8; `OCR_REQUIRED=1` — падение сборки).
  `--build-arg XATTOT_MODEL_URL/XATTOT_MODEL_SHA256` — модели Xattot (ONNX).
- `pyproject.toml`: extra `ocr` — запасной OCR раздела 3 (`paddleocr` 3.x + `paddlepaddle` 3.2.x: у 3.3+ нет
  колёс linux/aarch64); образ с `WITH_ML=1` ставит `ml` + `ocr`. `uv.lock` обновлён.
- `make demo` запускается в `worker-pipeline` (сети `backend` и `sandbox`: скриншоты лендингов доступны);
  `alembic check` загружает модели модулей (раньше ложно показывал `remove_table`).
- README: как идёт демо с инференсом и без; по умолчанию `WITH_ML=0`.

## M10 — collector: перепроверки и удаления, пропуски в ID (3 декабря 2026)

- Перепроверки через 1/24/48 ч запросом `t.me/<u>/<id>?embed=1`, запись `post_checks`
  (`ok`/`edited`/`deleted`/`album`); «Post not found» → интервал `deleted_from`/`deleted_to` + `post.deleted.v1`;
  медиа-группа — `album`, не удаление; правка — `post.edited.v1`.
- Пропуски `a < k < b` в ID: embed для `k`; не найден → заглушка поста с интервалом и `post.deleted.v1`
  (`stub: true`); найден → обычный пост; альбом → id добавляются к посту-альбому.

## M9 (inference) — OCR и признаки по тексту на картинке (3 декабря 2026)

- `inference.service.ocr(image) -> list[OcrWord]` (слово, уверенность, bbox в пикселях исходной картинки):
  Xattot (ONNX, onnxruntime, CPU) → PaddleOCR → пустой список с WARNING. Реализации порта `OCR`.
- В образ с `WITH_ML=1` ставится запасной движок PaddleOCR (PP-OCRv5), модели — при сборке; баннер синтетики
  распознаётся и локально (macOS), и в образе linux/arm64.

## M8 — песочница Playwright и синтетика (synthetic_sandbox, 3 декабря 2026)

- `sandbox/`: песочница на Playwright (Chromium) вместо заглушки M0 — `GET /health`, `POST /render`
  (финальный URL, HTML, скриншот PNG, цепочка переходов), ожидание до 10 с, без загрузок и отправки форм,
  жёсткий таймаут 30 с, `*.example` из `sandbox/landings` через перехват запросов, внутренние адреса и счётчики
  аналитики блокируются; отдельная сеть без доступа к postgres.
- Синтетика (раздел 9): `data/synthetic/make_synthetic.py` — детерминированный генератор: 20 каналов `@syn_…`,
  3 сети со своими Метрикой/промокодом/ботом/доменом и креативами (оригинал, обрезка, водяной знак, другой фон,
  пережатие), волны в 3+ каналах за ≤ 60 мин, сеть-посредник, 10 шумовых каналов с легальной рекламой,
  заблокированный домен + зеркало с тем же трекером, лендинги с JS-редиректом и meta refresh, посты-примеры 7.4,
  баннер для OCR; страницы в разметке `t.me/s`, `manifest.json`, `blocklist.csv`; `load(session)` для `make demo`.
- Тесты `tests/synthetic`, `tests/sandbox` (`test_live.py` — настоящий Chromium, маркер `integration`).

## M7 (inference) — PDQ + CLIP + MinHash для smart_search (3 декабря 2026)

- `pdq` (256 бит, качество), `pdq_variants` (обрезки 2–15 % для пары «оригинал / обрезка»), `clip` / `clip_batch`
  (open_clip ViT-B-32 / laion2b_s34b_b79k, CPU, L2-норма, 512, батчи по 16), `minhash` (128 перестановок,
  шинглы по 3 слова), `jaccard`, `image_similarity` = 0.35 × PDQ + 0.65 × CLIP (%), пороги 88/72 и 0.8,
  `model_info` — у каждого результата имя и версия модели.
- На синтетике варианты креатива дают ≥ 91.7 при пороге 88; разные креативы ≤ 60.1.

## M2 — knowledge: правила, словари, цитаты, публикация набора правил (3 декабря 2026)

- Схема `knowledge`: `legal_texts` (полнотекстовый `tsv` + GIN, ссылка на lex.uz обязательна), `dictionaries`,
  `dictionary_terms` (uz_lat/uz_cyr/ru, fuzzy), `rules` (draft/review/active/retired, версии), `rule_sets`
  (неизменяемые снимки правил, словарей и порогов).
- Правило становится active только через `POST /v1/rules/{id}/approve` (admin, утверждает не автор);
  `POST /v1/rule-sets/publish` → `rules.published.v1`; `GET /v1/rule-sets/active`; CRUD правил, словарей,
  цитат; поиск `GET /v1/legal-texts/search?q=`.
- Сиды: 9 правил таблицы 7.4 со ссылками на статьи, 7 словарей на трёх языках, 9 цитат ЗРУ-776;
  `python -m kuzatuv.seed knowledge` публикует rule_set v1.

## M1 — collector: парсер t.me/s, сохранение, планировщик, лимиты (3 декабря 2026)

- Таблицы `collector.channels`, `collector.posts`, `collector.post_checks` (все поля 7.1, без дублей
  `(channel_id, message_id)`).
- Парсер `t.me/s` (selectolax/lexbor): id, время, текст, просмотры, ссылки, упоминания, картинки, альбомы,
  шапка канала; HTML и картинки — в BlobStore (SHA-256), `post.captured.v1` / `post.edited.v1` в той же
  транзакции; `has_reklama_mark`, `gap_after_min`; телефоны вне текста поста маскируются.
- Клиент: только `t.me/s` и `?embed=1`, без cookies и авторизации, общий `TME_MAX_RPM`, задержка 0–3 с,
  429 → 60/120/300 с. Воркер `python -m kuzatuv.workers.collector`: APScheduler, hot/cold-опрос, история
  `?before=`, корректная остановка по SIGTERM.
- API каналов и постов; подписка `source.discovered.v1`; сид — 54 реальных публичных канала Узбекистана.
- Smoke 3 декабря: 54/54 канала опрошены, 934 поста, дублей 0.

## M0 — скелет, инфраструктура, core (3 декабря 2026)

- Репозиторий по разделу 4: пакет `kuzatuv/` (core, api, workers), `migrations/`, `tests/`, `contracts/events/`,
  `data/`, `docker-compose.yml`, `Dockerfile`, `Makefile`, `.env.example` (раздел 5), `pyproject.toml` +
  `uv.lock` со всеми зависимостями раздела 3 (extra `ml`, `dev`).
- core: настройки (pydantic-settings), async SQLAlchemy 2, transactional outbox `core.outbox` (UUIDv7,
  `FOR UPDATE SKIP LOCKED LIMIT 50`, 5 попыток с `last_error`), `core.inbox` для идемпотентности,
  конверт CloudEvents 1.0 и реестр обработчиков; `LocalBlobStore` (SHA-256, дедупликация, запрет
  перезаписи); Bearer-токены ролей inspector/admin, `hash_phone`/`mask_phone`, логи без телефонов и токенов;
  нормализация текста 6.2 (транслитерация узб./рус. кириллицы, апострофы, деобфускация, гомоглифы, флаги).
- Автообнаружение модулей: роутеры `api.py`, обработчики `handlers.py`, сиды `seed.py`, модели для Alembic.
- Alembic с веткой на модуль (`alembic upgrade heads`); миграция `core_0001`: `vector`, схемы всех модулей.
- docker compose: postgres (pgvector:pg16), migrate, api, worker-collector, worker-pipeline, sandbox
  (временная заглушка `/health` в отдельной сети без доступа к postgres), minio (профиль).
- Тесты: уникальная БД на pytest-сессию; outbox (идемпотентность, повторы, 5 попыток, SKIP LOCKED,
  конкурентные потребители), normalize, security, blob, миграции, автообнаружение; `make test` = ruff +
  pip-audit + pytest.
- Соглашения команды: `docs/CONVENTIONS.md`.
- Исправления по проверке Fable: логи и `core.outbox.last_error` без телефонов/токенов; нормализация
  (сокращения с точками, символы между словами, `ўъ`); фильтр autogenerate по схеме модуля; `.env` в compose;
  сборка из чистого клона без `data/`; контракт-тест схем событий против CONVENTIONS §4.3.
