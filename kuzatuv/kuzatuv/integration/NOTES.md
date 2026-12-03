# integration — заметки (на M0 зону временно вёл core)

## Состояние после M0
- `make up` поднимает стек, `/health` = 200, `/docs` = 200; `make test` (ruff + pip-audit + pytest) зелёный.
- На машине разработки 5432 занят Postgres.app → в локальном `.env` `POSTGRES_HOST_PORT=5433`
  (в compose по умолчанию 5432). conftest читает порт из env/.env.
- `worker-collector` перезапускается, пока collector не создаст `kuzatuv/workers/collector.py` (этап M1).
- `sandbox/` — временная заглушка (только /health), заменяет synthetic_sandbox (M8). Сеть `sandbox`
  отдельная: sandbox не резолвит `postgres`, api не видит sandbox, pipeline — в обеих сетях (проверено).

## TODO для интеграции
- `kuzatuv/demo.py`: контракт синтетики — сейчас ожидается `data/synthetic/make_synthetic.py` с
  `async def load(session) -> dict`; согласовать с synthetic_sandbox. Вывод ID дела — через
  `cases.service.list_queue(session)`.
- `Dockerfile`: добавить `COPY frontend ./frontend`, когда появится `frontend/index.html` (api раздаёт его
  на `/ui`); сейчас каталога нет.
- `Dockerfile` (WITH_ML=1) вызывает `python -m kuzatuv.inference.warmup`, если файл существует — inference
  должен положить туда загрузку весов (7.8: «веса скачиваются один раз при сборке образа»).
- Зависимости, которые агенты запишут в своих NOTES.md («Зависимости»), — внести в `pyproject.toml` и
  `uv lock`.
- Свести `changelog.d/*.md` в `CHANGELOG.md` по этапам.
- `tests/integration/test_subscriptions.py` пропускает ещё не созданные модули; на финале — без пропусков.
- 6.1-24: контракт-тест data каждого события против `contracts/events/<type>.json` (нет jsonschema в
  стеке — либо ручная проверка required/типов, либо добавить зависимость с обоснованием).

## Исправления по проверке Fable (3-07/4-25, 5-20)
- `migrations/env.py`: `include_object` фильтрует таблицы из `Base.metadata` по схеме (`-x module=<m>` →
  только схема `<m>`; без него — `ALL_SCHEMAS`). Проверено тестом на отдельной БД: ревизия для пробной
  таблицы `collector.*` не содержит `core.*`, `alembic upgrade heads` после неё проходит.
- `docker-compose.yml`: `env_file: [{path: .env, required: false}]` в `x-app` + необязательные переменные
  config.py сквозняком (`VAR:` без значения — берётся из shell, иначе не передаётся и не перетирает .env).
  Проверено `docker compose run` на изолированном тестовом сервисе (network_mode: none).

## Нужно от других
- core: в docs/CONVENTIONS.md §7 убрать оговорку «Пока фильтр в `migrations/env.py` не исправлен интеграцией,
  не полагайся на него…» — фильтр исправлен (`include_object` + `include_name`); ручная чистка ревизии
  больше не нужна (просмотреть файл ревизии всё равно полезно).

## Исправление по проверке Fable (13-01 / 0-12: data/ в чистом клоне)
- `Dockerfile`: `COPY data ./data` заменён на `RUN --mount=type=bind,source=.,target=/ctx` + `cp -R`, если
  `/ctx/data` есть; `data/seeds` и `data/synthetic` создаются всегда. bind-mount учитывает `.dockerignore`
  (`data/blobs` в образ не попадает). Проверено `docker build` на копии без `data/` и с `data/`.
- Добавлен `data/seeds/.gitkeep` (скелет раздела 4). Тест: `tests/integration/test_dockerfile.py`.
- synthetic_sandbox: положите `data/synthetic/.gitkeep` или реальные файлы — сейчас каталог пуст и в git не
  попадёт (сборке это уже не мешает, но скелет раздела 4 в клоне будет неполным).
- Просьба core (NOTES: «контракт-тест … сверять required с таблицей CONVENTIONS §4.3») выполнена:
  `tests/integration/test_contracts.py` парсит таблицу §4.3, сверяет её с `EVENT_PUBLISHERS` и для каждой
  опубликованной `contracts/events/<type>.json` проверяет `required` и типы полей (integer/number/string,
  nullable и array of integer по таблице). Пока схем модулей нет — тесты по событиям пропускаются.

## Исправления по проверке Fable (7.8-12/16, 3-17/7.8-03/17, 13-20/21/27/29, 0-13)
- `Dockerfile` (WITH_ML=1): `build-essential` только на время `uv sync` (pdqhash собирается из исходников на
  linux/arm64), затем `apt-get purge`; рантайм-библиотеки `libgl1 libglib2.0-0 libgomp1` (opencv из paddlex,
  paddle). До загрузки весов: `ENV HF_HOME=/opt/models/hf XATTOT_MODEL_DIR=/opt/models/xattot
  PADDLE_PDX_CACHE_HOME=/opt/models/paddlex PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK=True KUZATUV_PADDLE_LANG=ru`,
  `ARG XATTOT_MODEL_URL/XATTOT_MODEL_SHA256`. Загрузка (`download_weights`), проверка без сети (`--check`) и
  `scripts/check_inference.py` (PDQ/CLIP/MinHash — иначе падение; реальный OCR баннера в подпроцессе; сломанный
  движок удаляется, `OCR_REQUIRED=1` — падение), `chmod -R a+rX /opt/models` — в одном RUN (без дубля слоя);
  служебные каталоги paddlex `locks/temp/func_ret` — 1777 (пишутся в рантайме под `kuzatuv`). Затем
  `ENV HF_HUB_OFFLINE=1`. Пользователь `kuzatuv` с домашним каталогом.
- `pyproject.toml`: extra `ocr` = `paddlepaddle>=3.2,<3.3` (у 3.3+ нет колёс manylinux aarch64 на PyPI) +
  `paddleocr>=3.2,<3.8`; `uv lock`: numpy 2.5.5 → 2.3.5, pyyaml 6.0.4 → 6.0.2 (пины paddlex), +paddlex и deps.
  В `.venv` установлены paddlepaddle 3.2.2 + paddleocr 3.7.0; модели PaddleOCR скачаны в `~/.paddlex`.
- `Makefile`: `export KUZATUV_PADDLE_LANG ?= ru`, `export PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK ?= True`;
  цель `venv-ml`; `make demo` — в `worker-pipeline` (просьба synthetic_sandbox: сеть sandbox).
- `docker-compose.yml`: sandbox — `init: true`, `SANDBOX_HARD_TIMEOUT=30` (просьба synthetic_sandbox).
- `migrations/env.py`: модели грузятся и для `alembic check` (просьба collector). Тесты в
  `tests/integration/test_alembic_autogenerate.py`.
- `.env.example`: необязательные переменные inference (просьба inference); `tests/integration/test_compose_env.py`.
- `CHANGELOG.md`: сведены M1, M2, M7, M8, M9, M10 и инфраструктура из `changelog.d/*`.
- `tests/quality/test_ocr_banner.py` (ml): реальный OCR на `banner_ocr_kazino.jpg` — KAZINO/BONUS, bbox в границах,
  IoU рамки KAZINO с надписью ≥ 0.5.

## Нужно от других (после проверки 7.8) — ВЫПОЛНЕНО inference (все три пункта, проверено 3 декабря 2026)
- **inference** (`kuzatuv/inference/ocr.py`, `PaddleOCRBackend`) — выполнено: `paddle_cpu_threads()` = min(ядер, 8)
  (env `KUZATUV_OCR_THREADS`), `DEFAULT_PADDLE_LANG = "ru"` + алиас `cyrillic → ru`, `use_doc_orientation_classify`/
  `use_doc_unwarping` = False. История просьб ниже оставлена для справки.
  0. ВЫПОЛНЕНО. **Блокер OCR в образе (linux/arm64):** PaddleOCR 3.x по умолчанию `cpu_threads=10`
     (`paddleocr/_constants.py: DEFAULT_CPU_THREADS = 10`); в Docker Desktop 8 ядер → `predict()` падает с
     SIGSEGV (и det, и rec; paddlepaddle 3.0.0/3.1.1/3.2.2/3.3.1 — одинаково; env `OMP_NUM_THREADS`/
     `OPENBLAS_NUM_THREADS` не помогают). С `cpu_threads=8` (≤ ядер) полный конвейер в контейнере распознаёт
     `['KAZINO', 'BONUS 200%']`. Просьба: передавать в `PaddleOCR(...)` `cpu_threads=max(1, min(os.cpu_count() or 1,
     8))` (можно env `KUZATUV_OCR_THREADS`). Пока этого нет, `scripts/check_inference.py` при сборке видит segfault
     (код -11) и удаляет `paddleocr` из образа — `available()["ocr"]` там False (штатная деградация 7.8). После
     правки пересобрать `WITH_ML=1` — проверка пройдёт, OCR останется (или `--build-arg OCR_REQUIRED=1`).
  1. ВЫПОЛНЕНО. По умолчанию `KUZATUV_PADDLE_LANG="cyrillic"` — в paddleocr 3.x такого кода нет (`ValueError: No models are
     available for lang='cyrillic'`), движок не загружается и `available()["ocr"]` = False. В образе и в
     `make test` задано `KUZATUV_PADDLE_LANG=ru`, но голый `.venv/bin/pytest` без env пропускает OCR-тесты.
     Просьба: по умолчанию `ru` (PP-OCRv5 eslav, кириллица + латиница) или маппинг `cyrillic → ru` для 3.x.
  2. ВЫПОЛНЕНО. В наборе параметров для 3.x не выключены `use_doc_orientation_classify` и `use_doc_unwarping`: включается
     UVDoc, и рамки слов приходят в координатах «выпрямленной» картинки, а не исходной. На
     `banner_ocr_kazino.jpg` (512×512): с UVDoc `BONUS` = (9, 427, 282, 512), без него строка = (63, 392, 449, 450).
     Для M9 (рамка на баннере) передавать `use_doc_orientation_classify=False, use_doc_unwarping=False`
     (заодно не нужно скачивать модели UVDoc и PP-LCNet_x1_0_doc_ori при сборке).

## Исправление по проверке Fable (7.8-20: README/CHANGELOG об OCR в образе)
- README: абзац «Известное ограничение (linux/arm64…)» заменён фактическим состоянием — OCR в образе `WITH_ML=1`
  работает (`cpu_threads = min(ядер, 8)`, без UVDoc, язык `ru`), `KUZATUV_OCR_THREADS` необязательна. Команды
  проверки без сети исправлены: у `docker compose run` нет флага `--network` → `docker run --rm --network none
  kuzatuv-app:latest ...` (`download_weights --check --skip-ocr` и `scripts/check_inference.py --require-ocr`).
- CHANGELOG: из M9 убрана фраза об отключении OCR; добавлена запись об исправлениях inference и collector.
- `.env.example`: закомментированная `KUZATUV_OCR_THREADS`. Тесты: `tests/integration/test_docs_state.py`,
  `test_compose_env.py::test_env_example_covers_inference_env_vars`.
- Пересборка: `WITH_ML=1 make up` → в логе сборки «OCR работает: paddleocr 3.7.0: KAZINO BONUS 200%», `/health` ok;
  `kuzatuv-k-ml:latest` перетегирован на тот же образ (3d025ce03bd5); `check_inference.py --require-ocr` без сети —
  код 0. `make seed && make demo` — 91 событие, 0 ошибок; ID дела пока нет (модуль cases не создан).
- Замечание: `COPY pyproject.toml uv.lock README.md` стоит до `uv sync`, поэтому правка README сбрасывает кэш
  слоя с ML-зависимостями. README в образе после правки команд не пересобран (на работу не влияет).

## Исправления по проверке Fable (G-28, G-29)
- G-28: `tests/integration/test_pipeline_synthetic.py` — сквозной прогон синтетики через все модули (реестр
  `build_registry(strict=True)`). Мутационная проверка: если поставить classificator перед graph в `MODULE_ORDER`,
  тест редиректа на заблокированный домен падает (`['no_reklama_mark']` без `blocked_domain`) — G-27 ловится.
  Inference без весов подменён детерминированными признаками из `manifest.images` (PDQ/CLIP/OCR с bbox, а также
  `model_info`/`available`, чтобы не грузить PaddleOCR); с весами — `test_pipeline_synthetic_real_models` (`ml`, ~2.5 мин).
- G-29: CHANGELOG сведён (M3, M4, M7 smart_search, M9 classificator, M12, волна B); `.env.example` + README —
  переменные модулей; `make up` пересобран, в основной БД 5 голов alembic (collector, knowledge, classificator,
  smart_search, graph), `make seed` выполнен.
- Для финала: когда появятся cases/integrator — расширить `test_pipeline_synthetic.py` (дело с наибольшим баллом,
  сценарий tz74_a после подтверждения дела) и убрать пропуски в `test_subscriptions.py`/`test_contracts.py`.
