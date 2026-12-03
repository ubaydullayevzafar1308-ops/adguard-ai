# Mentalista

MVP поиска недобросовестной рекламы в публичных Telegram-каналах (хакатон FairTech, трек AI-17).
Mentalista собирает посты, ставит объяснимый балл, склеивает рекламу в сети по общим уликам и отдаёт
инспектору очередь с доказательствами. **Решение о нарушении всегда принимает человек.**

ТЗ: [`Kuzatuv_TZ_MVP.md`](Kuzatuv_TZ_MVP.md) · соглашения команды: [`docs/CONVENTIONS.md`](docs/CONVENTIONS.md) ·
журнал: [`CHANGELOG.md`](CHANGELOG.md)

## Быстрый старт

```bash
cp .env.example .env          # смените токены и PHONE_HMAC_SECRET
# если порт 5432 занят локальным Postgres: echo POSTGRES_HOST_PORT=5433 >> .env
make up                       # docker compose up --build + ожидание /health
curl localhost:8000/health    # {"status":"ok","db":"ok"}
open http://localhost:8000/docs
make seed                     # сиды модулей
make demo                     # синтетика -> конвейер -> ID дела с наибольшим баллом
make down
```

Все эндпоинты, кроме `/health` и `/docs`, требуют `Authorization: Bearer <API_TOKEN_INSPECTOR|API_TOKEN_ADMIN>`.

## Сервисы (docker compose)

| Сервис | Команда | Порт |
|---|---|---|
| postgres | `pgvector/pgvector:pg16` | 5432 (`POSTGRES_HOST_PORT`) |
| migrate | `alembic upgrade heads` (одноразовый) | — |
| api | `uvicorn kuzatuv.api.main:app` | 8000 |
| worker-collector | `python -m kuzatuv.workers.collector` | — |
| worker-pipeline | `python -m kuzatuv.workers.pipeline` | — |
| sandbox | Playwright, только из pipeline, отдельная сеть без postgres | 8100 (внутренний) |
| minio (профиль `minio`) | `minio/minio` | 9000 |

## Инференс (PDQ, CLIP, OCR) и как идёт демо

**По умолчанию `WITH_ML=0`**: `make up` собирает образ без torch/open_clip/pdqhash/OCR (быстро, ~0.9 ГБ).
В таком стеке PDQ и CLIP недоступны, а `inference.service.ocr()` возвращает пустой список с предупреждением в
логе (7.8) — `make demo` проходит (синтетика → конвейер → ID дела), но сходство креативов по картинкам
(smart_search, M7) и признаки по тексту на баннерах (M9) не считаются: балл строится по тексту поста, ссылкам и
уликам graph.

**Демо с инференсом** — образ с `WITH_ML=1` (torch CPU, open_clip ViT-B-32, pdqhash, onnxruntime и запасной OCR
PaddleOCR PP-OCRv5; ~5 ГБ, первая сборка 10–20 минут, нужна сеть):

```bash
WITH_ML=1 make up             # или echo WITH_ML=1 >> .env && make up
make seed && make demo
# проверка образа без сети: веса CLIP скачаны при сборке и грузятся из /opt/models
docker run --rm --network none kuzatuv-app:latest \
  python -m kuzatuv.inference.download_weights --check --skip-ocr
# и реальный OCR баннера синтетики (код 0 — OCR работает)
docker run --rm --network none kuzatuv-app:latest python scripts/check_inference.py --require-ocr
```

- Веса скачиваются **один раз при сборке** (`python -m kuzatuv.inference.download_weights`) в `/opt/models`
  (`HF_HOME=/opt/models/hf`, `PADDLE_PDX_CACHE_HOME=/opt/models/paddlex`, `XATTOT_MODEL_DIR=/opt/models/xattot`);
  в рантайме `HF_HUB_OFFLINE=1`, сеть моделям не нужна. При сборке `scripts/check_inference.py` считает PDQ,
  CLIP и MinHash без сети (ошибка — сборка падает) и прогоняет **реальный OCR** синтетического баннера в отдельном
  процессе. Если движок OCR падает, по умолчанию `paddleocr` удаляется из образа и inference деградирует по 7.8
  (`ocr()` → `[]` с предупреждением), чтобы не ронять `worker-pipeline`; `--build-arg OCR_REQUIRED=1` — вместо
  этого сборка падает.
- **OCR в образе работает и на linux/arm64 (Docker на Apple Silicon):** адаптер inference передаёт PaddleOCR
  `cpu_threads = min(ядер, 8)` (умолчание PaddleOCR 3.x — 10 потоков — падало с segfault при 8 ядрах Docker
  Desktop), выключает выпрямление документа (UVDoc), поэтому рамки слов — в пикселях исходной картинки, язык по
  умолчанию `ru`. При сборке проверка выше распознаёт баннер синтетики (`KAZINO`, `BONUS 200%`); проверка готового
  образа без сети — команда `check_inference.py --require-ocr` выше. Переменная `KUZATUV_OCR_THREADS` необязательна (переопределяет число потоков, не больше числа
  ядер и `OMP_NUM_THREADS`).
- OCR: основной — Xattot (ONNX, CPU). Публичных моделей Xattot нет, поэтому они передаются архивом
  (`det.onnx`, `rec.onnx`, `dict.txt`): `docker compose build --build-arg XATTOT_MODEL_URL=<url>
  --build-arg XATTOT_MODEL_SHA256=<sha256>`. Без них работает запасной PaddleOCR (`KUZATUV_PADDLE_LANG=ru` —
  модель «eslav»: кириллица + латиница).
- Инференс выполняется на CPU в процессе `worker-pipeline`; на Apple Silicon образ собирается под linux/arm64
  (`pdqhash` компилируется при сборке, компилятор потом удаляется).
- Локально (без Docker): `make venv-ml` — extra `ml` и `ocr` в `.venv` и загрузка весов в кэш пользователя;
  тесты `ml` в `tests/inference`, `tests/synthetic`, `tests/quality` тогда идут без пропусков.

## Разработка

```bash
make venv                     # .venv: Python 3.12, основные + dev зависимости
make db                       # только postgres
make test                     # ruff + pip-audit + pytest
.venv/bin/pytest tests/core -q
```

Сквозная проверка конвейера на синтетике (раздел 11): `.venv/bin/pytest tests/integration/test_pipeline_synthetic.py`
— сиды → `make_synthetic.load` → обработчики всех модулей до опустошения outbox → ровно 3 сети, зеркало, красный
сигнал в каждой сети, повторный прогон без дублей (с весами inference — тот же прогон под маркером `ml`).

Необязательные переменные модулей (закомментированы в `.env.example`): `CLASSIFICATOR_RESCORE_ON_PUBLISH`
(`all`|`queue`|`none` — что пересчитывать при публикации набора правил), `CLASSIFICATOR_RESCORE_LIMIT`,
`KUZATUV_GRAPH_OCR` (`0` — без OCR в уликах graph), `KUZATUV_GRAPH_LINK_RECHECK_HOURS` (перепроверка ссылок),
пути сидов `KUZATUV_GRAPH_SEEDS`, `KUZATUV_REQUEST_TEMPLATES`, `KUZATUV_KNOWLEDGE_SEEDS`.

Структура: `kuzatuv/core` — общие компоненты (настройки, БД, outbox-события CloudEvents, BlobStore,
безопасность, нормализация текста); `kuzatuv/<модуль>` — collector, smart_search, knowledge, classificator,
graph, cases, integrator, inference; `kuzatuv/api/main.py` и `kuzatuv/workers/pipeline.py` находят роутеры и
обработчики модулей автоматически. Миграции — Alembic с веткой на модуль (`migrations/<модуль>/`).
