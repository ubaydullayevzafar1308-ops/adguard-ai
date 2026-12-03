# Kuzatuv — соглашения команды

Обязательны для всех агентов. Источник требований — `Kuzatuv_TZ_MVP.md`; чек-лист — `docs/tz_checklist.md`
(ведёт контролёр, не редактировать). Этот файл ведёт владелец `core`.

---

## 1. Владение путями

Пиши **только** в свои пути. Чужие файлы не редактируй и не удаляй. Если нужно изменение в чужом/общем
файле — запиши в `kuzatuv/<твой модуль>/NOTES.md`, раздел «Нужно от других», а в коде сделай вызов по
согласованному имени + `# TODO(вопрос): ...`.

| Зона | Пути |
|---|---|
| core | `kuzatuv/core/**`, `migrations/core/**`, `tests/core/**`, `tests/conftest.py`, `docs/CONVENTIONS.md` |
| integration | `docker-compose.yml`, `Dockerfile`, `.dockerignore`, `Makefile`, `pyproject.toml`, `uv.lock`, `.env.example`, `.gitignore`, `alembic.ini`, `migrations/env.py`, `migrations/script.py.mako`, `kuzatuv/__init__.py`, `kuzatuv/api/**`, `kuzatuv/workers/__init__.py`, `kuzatuv/workers/pipeline.py`, `kuzatuv/seed.py`, `kuzatuv/demo.py`, `contracts/events/cloudevent.json`, `CHANGELOG.md`, `README.md`, `tests/integration/**`, `tests/quality/**`, `scripts/**` |
| collector | `kuzatuv/collector/**`, `kuzatuv/workers/collector.py`, `migrations/collector/**`, `tests/collector/**`, `data/seeds/collector/**` |
| knowledge | `kuzatuv/knowledge/**`, `migrations/knowledge/**`, `tests/knowledge/**`, `data/seeds/knowledge/**` |
| inference | `kuzatuv/inference/**`, `tests/inference/**` |
| synthetic_sandbox | `data/synthetic/**`, `sandbox/**`, `tests/synthetic/**`, `tests/sandbox/**` |
| classificator | `kuzatuv/classificator/**`, `migrations/classificator/**`, `tests/classificator/**` |
| smart_search | `kuzatuv/smart_search/**`, `migrations/smart_search/**`, `tests/smart_search/**` |
| graph | `kuzatuv/graph/**`, `migrations/graph/**`, `tests/graph/**`, `data/seeds/requests/**`, `data/seeds/graph/**` |
| cases | `kuzatuv/cases/**`, `migrations/cases/**`, `tests/cases/**` |
| integrator | `kuzatuv/integrator/**`, `migrations/integrator/**`, `tests/integrator/**` |
| frontend | `frontend/**` |

Каждой зоне дополнительно принадлежат: `contracts/events/<события, которые публикует модуль>.json`,
`changelog.d/<зона>.md`, `kuzatuv/<зона>/NOTES.md`.

`sandbox/Dockerfile` и `sandbox/server.py` на этапе M0 — временная заглушка (только `/health`); их полностью
заменяет synthetic_sandbox.

---

## 2. Окружение

* Python 3.12, общий venv: `.venv` (создан `uv venv .venv --python 3.12 --seed`; основные + dev
  зависимости: `uv pip install --python .venv/bin/python -e ".[dev]"`).
* Запуск: `.venv/bin/python`, `.venv/bin/pytest`, `.venv/bin/ruff`.
* Зависимости — **только из раздела 3 ТЗ** (все уже перечислены в `pyproject.toml`; ML — extra `ml`).
  Если чего-то нет в venv: `uv pip install --python .venv/bin/python <pkg>` и запиши в своём `NOTES.md`,
  раздел «Зависимости» (в `pyproject.toml` добавит интеграция).
* **Не запускай `uv sync`** в общем `.venv` (он удалит пакеты, поставленные другими агентами, например ML).
* БД: общий контейнер `postgres` (`docker compose up -d postgres`, или `make db`).
  **Никогда** не делай `docker compose down`, `down -v`, не удаляй volumes и не меняй порты.
  Порт на хосте — `POSTGRES_HOST_PORT` из `.env` (на машине разработки **5433**, т.к. 5432 занят
  локальным Postgres.app); внутри docker-сети — всегда `postgres:5432`.

---

## 3. Структура модуля

```text
kuzatuv/<module>/
  __init__.py
  models.py      # ORM-таблицы СВОЕЙ схемы
  schemas.py     # Pydantic-модели (DTO) API и service
  service.py     # публичные функции модуля — единственный вход для соседей
  handlers.py    # register(registry) + реакции на события
  api.py         # router = APIRouter(...)  (если есть HTTP)
  seed.py        # async def seed(session) (если есть сиды)
  NOTES.md
```

Правила:

1. **Модуль не импортирует `models.py` (и вообще ничего, кроме `service`) другого модуля.** Данные соседа —
   через `kuzatuv.<сосед>.service` или через событие. Импорт `kuzatuv.core.*` — можно всем.
2. В таблицы пишет только модуль-хозяин. Внешних ключей между схемами разных модулей нет — только «голые» id
   (`post_id: int`), FK — только внутри своей схемы.
3. Сосед ещё не готов → вызывай его через согласованное имя (список ниже), в тестах подменяй
   (`monkeypatch.setattr("kuzatuv.graph.service.get_post_evidence", fake)`), импорт делай внутри функции
   или через `importlib`, чтобы модуль загружался и без соседа.

### 3.1 Стиль service-функций

* Все функции, которые работают с БД, — `async`, **`session: AsyncSession` первым позиционным аргументом**:
  `async def get_post(session: AsyncSession, post_id: int) -> PostOut | None`.
* Функции без БД (inference: `ocr`, `pdq`, `clip`, `minhash`) — обычные синхронные, без session.
* **Транзакцией владеет вызывающий.** service-функции и обработчики не вызывают `commit()`/`rollback()`;
  можно `flush()` (например, чтобы получить id) и `session.begin_nested()` для локального SAVEPOINT.
  Коммитят: API-зависимость `SessionDep`, потребитель outbox, `session_scope()` в воркерах/CLI, `seed`.
* Возвращают **Pydantic-модели** из `schemas.py` (или `dict`/`list` простых типов), **никогда ORM-объекты**.
  DTO, которые нужны соседям, реэкспортируй из `service.py` (`from .schemas import PostOut as PostOut`):
  соседи импортируют только `service`.
* Не найдено → `None` (для `get_*`), пустой список для `list_*`. Ошибка валидации → `ValueError`
  с русским текстом (API превращает в 4xx).
* Время — `datetime` с tz UTC (`kuzatuv.core.db.utcnow()`), в БД — `timestamptz`.
* PK таблиц — `BigInteger` identity (`mapped_column(BigInteger, Identity(), primary_key=True)`), если ТЗ не
  требует иного (outbox — UUIDv7, `kuzatuv.core.ids.uuid7()`).

### 3.2 Согласованные публичные функции (минимум; session первым аргументом)

| Модуль | Функции |
|---|---|
| collector.service | `get_post(s, post_id)`, `get_posts(s, ids)`, `get_channel(s, channel_id)`, `get_channel_by_username(s, username)`, `list_channels(s, ...)`, `add_channel(s, username, source, priority, title=None, subscribers=None) -> (channel, created: bool)`, `ingest_page_html(s, username, html, fetched_at)`, `post_permalink(s, post_id)` |
| knowledge.service | `get_active_rule_set(s) -> {version, thresholds, rules, dictionaries}`, `get_legal_texts(s, ids)`, `get_legal_text(s, id)`, `search_legal_texts(s, q)`, `get_dictionary_terms(s, code)` |
| inference.service | `ocr(image_bytes) -> list[OcrWord]`, `pdq(image_bytes) -> (bits, quality)`, `clip(image_bytes)`, `clip_batch(list) -> list[list[float]]`, `minhash(text) -> bytes`, `model_info()` (без session) |
| smart_search.service | `max_similarity_to_confirmed(s, post_id) -> float \| None`, `similar_posts(s, post_id, limit) -> list[{post_id, similarity, kind}]`, `get_group_for_post(s, post_id)`, `get_creative_group(s, group_id)` |
| graph.service | `get_post_evidence(s, post_id) -> {domains, bots, promos, phone_hashes, trackers}`, `is_blocked_or_mirror(s, domain) -> bool`, `domain_status(s, domain)`, `channels_count_for_entity(s, type, value) -> int`, `get_cluster_for_post(s, post_id)`, `get_cluster(s, cluster_id)`, `list_clusters(s, min_confidence)`, `list_domains(s, status)`, `import_blocked_domains(s, rows) -> report` |
| classificator.service | `get_latest_signal(s, post_id)`, `get_signal(s, signal_id)`, `add_label(s, post_id, label, by_user)`, `recompute(s, post_id)` |
| cases.service | `get_case(s, case_id)`, `list_queue(s, status=None, min_score=None)`, `list_cases_between(s, from_, to)`, `stats(s)` |

---

## 4. События (outbox) — `kuzatuv.core.events`

### 4.1 Публикация

```python
from kuzatuv.core.events import publish, POST_CAPTURED

async def save_post(session, ...):
    session.add(post)
    await session.flush()                      # нужен post.id
    await publish(
        session,
        POST_CAPTURED,
        f"post/{username}/{message_id}",
        {"post_id": post.id, "channel_id": channel.id, "username": username, "message_id": message_id},
    )  # поля data — по таблице §4.3
    # НЕ коммитить: commit сделает вызывающий — данные и событие попадут в БД атомарно
```

* `publish(session, type, subject, data, *, source=None) -> uuid.UUID` пишет строку в `core.outbox` в той
  же транзакции. `source` по умолчанию `kuzatuv/<модуль-публикатор>` из каталога раздела 8.
* `type` — `<сущность>.<действие>.v<N>`; константы всех 13 типов — в `kuzatuv.core.events`
  (`POST_CAPTURED`, `AD_FLAGGED`, …). Каталог: `EVENT_PUBLISHERS`, `EVENT_SUBSCRIBERS`.
* `subject` — `<сущность>/<ключ>`: `post/daryo/139781`, `case/42`, `domain/example.uz`, `cluster/7`.
* `data` — минимум: идентификаторы и то, что нужно слушателю для решения (детали — через service).
  Значения сериализуются в JSON автоматически (datetime → ISO, UUID → str).
* Схема `data` каждого публикуемого события — `contracts/events/<type>.json` (JSON Schema 2020-12,
  `"type": "object"`, `required`, примеры). Конверт — `contracts/events/cloudevent.json`. Контракт-тест
  интеграции сверяет файлы с каталогом.
* **Поля `data` зафиксированы таблицей §4.3** — публикатор кладёт в `data` как минимум эти поля с этими
  именами и типами, а в `contracts/events/<type>.json` перечисляет их в `required`. Слушатель опирается
  только на поля из таблицы (остальное — через service публикатора).

### 4.2 Подписка

`kuzatuv/<module>/handlers.py`:

```python
from sqlalchemy.ext.asyncio import AsyncSession
from kuzatuv.core.events import AD_FLAGGED, CloudEvent, HandlerRegistry

def register(registry: HandlerRegistry) -> None:
    registry.register(AD_FLAGGED, on_ad_flagged)

async def on_ad_flagged(session: AsyncSession, event: CloudEvent) -> None:
    post_id = event.data["post_id"]
    ...  # можно публиковать новые события в той же session
```

* Обработчик — `async def (session, event)`. Не коммитит. Выполняется в SAVEPOINT вместе с записью в
  `core.inbox(event_id, handler)` — повторная доставка того же `event_id` обработчик не вызывает.
  Имя обработчика (`module.qualname`) — ключ inbox: не переименовывай обработчики без нужды.
* Исключение в обработчике → его изменения откатываются, `attempts += 1`, `last_error`; событие
  повторится (успевшие обработчики повторно не вызываются). После 5 попыток событие пропускается
  (остаётся с `processed_at IS NULL`, `attempts = 5`, `last_error`).
* Обработчик всё равно должен быть идемпотентным по смыслу (upsert по естественному ключу:
  `(channel_id, message_id)`, `(type, value)` и т.п.).
* `workers/pipeline.py` сам находит `handlers.py` всех модулей и вызывает `register(registry)`.
* Обработчики одного события выполняются по очереди в порядке `core.modules.MODULE_ORDER` (collector, knowledge,
  inference, smart_search, graph, classificator, cases, integrator), все — в одной транзакции пачки, поэтому
  следующий видит записи предыдущего. На `post.captured.v1` graph записывает улики поста (конечные домены после
  редиректов, промокоды, боты) раньше, чем classificator считает сигнал (`blocked_domain`, `shared_promo_or_bot`).
  smart_search, кроме каталога раздела 8, слушает `case.confirmed.v1`/`case.dismissed.v1` (для
  `max_similarity_to_confirmed`).

### 4.3 Контракт полей `data` (раздел 8 ТЗ)

Обязательные поля (`required` в JSON Schema). Дополнительные поля публикатор может добавлять, но слушатели
не должны от них зависеть без записи в этой таблице. `post_id`, `channel_id`, `signal_id`, `case_id`,
`cluster_id`, `group_id`, `message_id`, `version` — integer; `score`, `similarity` — number; остальное — string.

| Событие | Публикатор | `subject` | Обязательные поля `data` |
|---|---|---|---|
| `post.captured.v1` | collector | `post/<username>/<message_id>` | `post_id`, `channel_id`, `username`, `message_id` |
| `post.edited.v1` | collector | `post/<username>/<message_id>` | `post_id`, `channel_id`, `username`, `message_id` |
| `post.deleted.v1` | collector | `post/<username>/<message_id>` | `post_id`, `channel_id`, `username`, `message_id` |
| `source.discovered.v1` | smart_search, graph | `channel/<username>` | `username`, `reason` (`"mention"`, `"link"`, `"forward"`, `"creative"`, `"graph"`), `post_id` (integer или `null` — пост, где найден источник) |
| `creative.grouped.v1` | smart_search | `group/<group_id>` | `group_id`, `post_id`, `similarity` (0..1) |
| `rules.published.v1` | knowledge | `rule_set/<version>` | `version` |
| `ad.flagged.v1` | classificator | `post/<username>/<message_id>` | `post_id`, `signal_id`, `score` (0..100), `rule_set_version` (integer) |
| `cluster.updated.v1` | graph | `cluster/<cluster_id>` | `cluster_id`, `post_ids` (array of integer) |
| `network.found.v1` | graph | `cluster/<cluster_id>` | `cluster_id`, `post_ids` (array of integer) |
| `domain.status_changed.v1` | graph | `domain/<domain>` | `domain`, `old_status` (string или `null` для нового домена), `new_status` |
| `case.confirmed.v1` | cases | `case/<case_id>` | `case_id`, `post_id`, `signal_id` |
| `case.dismissed.v1` | cases | `case/<case_id>` | `case_id`, `post_id`, `signal_id` |
| `evidence.packed.v1` | cases | `case/<case_id>` | `case_id`, `sha256` (hex SHA-256 ZIP-пакета) |

Пример из ТЗ (раздел 8): `ad.flagged.v1` → `{"post_id": 1024, "signal_id": 88, "score": 95, "rule_set_version": 3}`.
Телефонов в открытом виде в `data` нет (только `hash_phone`), как и везде вне сырого текста поста.

---

## 5. Автообнаружение (общие файлы трогать не нужно)

| Файл модуля | Кто использует | Требование |
|---|---|---|
| `api.py` | `kuzatuv/api/main.py` | атрибут `router: APIRouter`; подключается с `Depends(require_auth)` |
| `handlers.py` | `kuzatuv/workers/pipeline.py` | функция `register(registry)` |
| `seed.py` | `python -m kuzatuv.seed [модуль ...]` | `seed(session)` async или sync, идемпотентный; каждый модуль — своя транзакция; порядок `core.modules.MODULE_ORDER` (collector, knowledge, inference, smart_search, graph, classificator, cases, integrator) |
| `models.py` | `migrations/env.py` (autogenerate) | таблицы со `__table_args__ = {"schema": "<module>"}` на `kuzatuv.core.db.Base` |

* `KUZATUV_MODULES=collector,graph` — ограничить автообнаружение списком модулей.
* `KUZATUV_DISCOVERY_STRICT` (по умолчанию `true`; в тестах `0`): ошибка импорта `api.py`/`handlers.py`
  роняет запуск; в нестрогом режиме — лог ERROR и модуль пропускается. Интеграционные тесты — строгие.
* В роутерах модулей указывай полные пути (`/v1/channels`), `tags=["<модуль>"]`.

---

## 6. HTTP API

```python
from fastapi import APIRouter, HTTPException
from kuzatuv.core.db import SessionDep
from kuzatuv.core.security import AuthDep, InspectorDep, AdminDep

router = APIRouter(tags=["cases"])

@router.get("/v1/cases/{case_id}")
async def get_case(case_id: int, session: SessionDep, principal: AuthDep): ...

@router.post("/v1/cases/{case_id}/decision")
async def decide(case_id: int, body: DecisionIn, session: SessionDep, principal: InspectorDep): ...
```

* **Сессия — только через `SessionDep`** (`Depends(get_session, scope="function")`): commit выполняется до
  отправки ответа, при исключении — rollback. Не используй голый `Depends(get_session)`.
* Все пути модулей требуют токен автоматически (401). Роль — `InspectorDep` / `AdminDep` (403 при чужой
  роли). Роли не иерархичны: решение по делу — только `inspector`, утверждение правил — только `admin`.
  `principal.user` — значение для полей `by_user` / `decided_by` / `approved_by`.
* Без токена доступны только `/health`, `/docs` (+ `/openapi.json`, статика фронта `/ui`).
* Ошибки: `HTTPException(404, detail="Дело не найдено")` — тексты на русском.
* Телефоны в ответах — только `mask_phone()`; в открытом виде допускаются лишь внутри `text_raw` поста.
* Файлы от клиента: проверяй размер и тип, не используй имя файла клиента как путь (кладём в BlobStore).

---

## 7. Миграции (Alembic, ветки по модулям)

* Одна история, `version_locations` = `migrations/core` + `migrations/<module>` для каждого модуля.
  Применение: `alembic upgrade heads` (`make migrate` в контейнере). Таблица версий — `public.alembic_version`.
* `migrations/core/core_0001_init.py` (branch `core`): `CREATE EXTENSION vector`, схемы `core`, `collector`,
  `smart_search`, `knowledge`, `classificator`, `graph`, `cases`, `integrator`, `inference`; таблицы
  `core.outbox`, `core.inbox`. Схемы модулей уже созданы — `CREATE SCHEMA` в ревизиях модулей не нужен.
* **Первая ревизия модуля** (пример для collector; DATABASE_URL — к тестовой/общей БД, см. ниже):

  ```bash
  export DATABASE_URL=postgresql+asyncpg://kuzatuv:kuzatuv@localhost:5433/kuzatuv
  .venv/bin/alembic upgrade heads
  .venv/bin/alembic -x module=collector revision --autogenerate \
      --head=base --branch-label=collector --depends-on=core_0001 \
      --version-path=migrations/collector --rev-id=collector_0001 -m "collector: init"
  ```

  `-x` — **глобальная** опция alembic: она пишется **до** подкоманды `revision`
  (`alembic revision ... -x module=...` падает с `unrecognized arguments: -x module=collector`).
  Без autogenerate — то же без `-x module=...` и `--autogenerate`, таблицы пишешь руками (`op.create_table(...,
  schema="collector")`). Проверь, что в файле `down_revision = None`, `branch_labels = ("collector",)`,
  `depends_on = "core_0001"`.
* **Следующие ревизии**:

  ```bash
  .venv/bin/alembic -x module=collector revision --autogenerate --head=collector@head \
      --rev-id=collector_0002 -m "collector: post_checks"
  ```

* Фильтр autogenerate в `migrations/env.py` (`include_name` — для объектов, отражённых из БД,
  `include_object` — для объектов `Base.metadata`):
  * с `-x module=<m>` в ревизию попадают **только** таблицы схемы `<m>` и их колонки, индексы и
    ограничения; таблицы других схем (`core.outbox`/`core.inbox`, модели соседей) — и из metadata, и из
    БД — игнорируются, ручная чистка ревизии не нужна;
  * без `-x module` сравниваются все схемы проекта (`ALL_SCHEMAS` из `kuzatuv.core.db`), посторонние
    схемы (`public` и т.п.) не учитываются — такую ревизию в ветке модуля не создавай.

  Просмотреть файл ревизии после генерации всё равно стоит (autogenerate не видит переименований,
  `CHECK`-ограничений, `server_default` в сложных выражениях, индексов `USING hnsw/ivfflat`).
* Идентификаторы ревизий — `<module>_NNNN` (уникальны глобально). После генерации: просмотри файл,
  `.venv/bin/ruff check --fix migrations/<module>` и `.venv/bin/ruff format migrations/<module>`.
* Миграции **не вставляют данные** (данные — `seed.py`): тесты очищают все таблицы между тестами.
* Файл ревизии должен быть рабочим в любой момент (его подхватывают тесты всех агентов).
  Пиши файл целиком сразу; сломанная ревизия ломает `tests/` у всех.
* pgvector: `from pgvector.sqlalchemy import Vector` → `mapped_column(Vector(512))`; шаблон ревизии уже
  импортирует `pgvector.sqlalchemy`. Индексы ivfflat/hnsw — `op.execute("CREATE INDEX ... USING hnsw ...")`.

---

## 8. Тесты

* Свои тесты — `tests/<module>/` (+ `__init__.py`), запуск `.venv/bin/pytest tests/<module> -q`.
  Перед завершением работы: тесты зелёные, `.venv/bin/ruff check <свои пути>` чистый.
* `asyncio_mode = auto` (маркер `@pytest.mark.asyncio` не нужен), event loop — один на сессию;
  `--import-mode=importlib`. **Не импортируй `tests.conftest`** — значения бери из фикстур/`os.environ`.
* Маркеры: `ml` (тяжёлые ML; используй `pytest.importorskip("torch")` и т.п.), `network` (реальная
  сеть; по умолчанию не запускаются), `integration`.
* Никаких реальных сетевых вызовов: httpx мокается `respx` (`@respx.mock`), песочница — `respx` на
  `SANDBOX_URL` (в тестах `http://sandbox.test:8100`).
* Фикстуры `tests/conftest.py`:

  | Фикстура | Что даёт |
  |---|---|
  | `test_database_url` (session) | уникальная БД `kuzatuv_test_<uuid7>` в общем postgres, миграции `heads` применены, в конце удаляется |
  | `sessionmaker` | `async_sessionmaker` тестовой БД (тот же, что у приложения/потребителя); **после теста все таблицы всех схем очищаются** (`TRUNCATE … RESTART IDENTITY CASCADE`) |
  | `db_session` | `AsyncSession`; чтобы данные увидели API/потребитель — `await db_session.commit()` |
  | `blob_store` | `LocalBlobStore(tmp_path)`; подменяет `core.blob.get_blob_store()` |
  | `app` | `create_app()` со всеми роутерами модулей, на тестовой БД и `blob_store` |
  | `client` | `httpx.AsyncClient(ASGITransport(app))`, base_url `http://test` |
  | `inspector_headers`, `admin_headers` | `{"Authorization": "Bearer <токен>"}` |
  | `run_outbox` | `await run_outbox()` — прогнать потребителя до опустошения (реестр всех модулей) или `await run_outbox(registry=my_registry)`; возвращает `BatchResult(fetched, processed, failed, dead)` |

* Тестовые env (выставляет conftest): `API_TOKEN_INSPECTOR=test-inspector-token`,
  `API_TOKEN_ADMIN=test-admin-token`, `PHONE_HMAC_SECRET=test-phone-hmac-secret`,
  `SANDBOX_URL=http://sandbox.test:8100`, `KUZATUV_DISCOVERY_STRICT=0`.
* DSN админа: `KUZATUV_TEST_PG_DSN` или `postgresql+asyncpg://kuzatuv:kuzatuv@localhost:<POSTGRES_HOST_PORT>/kuzatuv`
  (порт из env или `.env`; по умолчанию 5432). БД создаётся только для тестов, которым она нужна.
* Повторная доставка событий: в тестах своих обработчиков проверяй, что двойной прогон
  (`processed_at = NULL` + `run_outbox()` или прямой вызов обработчика дважды) не создаёт дублей.

---

## 9. BlobStore — `kuzatuv.core.blob`

```python
from kuzatuv.core.blob import get_blob_store
store = get_blob_store()
sha = await store.put(html_bytes, "text/html")   # путь = sha256, дедупликация
data = await store.get(sha)                      # BlobNotFoundError / BlobCorruptedError
meta = await store.meta(sha)                     # BlobMeta(sha256, size, content_type)
```

* Файлы адресуются только по SHA-256 (`<BLOB_DIR>/<sha[:2]>/<sha>`), только для чтения; перезаписи и
  удаления нет. Не пиши в `BLOB_DIR` через `open()` — только через порт.
* В API — `Depends(get_blob_store)` (в тестах подменяется фикстурой).
* Порты для ML (`OCR`, `ImageEmbedder`, `Hasher`, `OcrWord`, `PdqHash`, `ModelInfo`) — `kuzatuv.core.ports`.

---

## 10. Безопасность и данные

* `kuzatuv.core.security`: `hash_phone(raw)` (HMAC-SHA256 от `998XXXXXXXXX`), `mask_phone(raw)`
  (`+998 90 ***-**-12`), `normalize_phone`, `mask_phones_in_text`, `UZ_PHONE_RE` (регулярка из 7.5).
* Телефон в открытом виде — **только** внутри сырого текста поста. В графе/таблицах — хеш, на экране — маска.
* Запрещено: LLM и внешние AI API; вход в аккаунты Telegram/Instagram; сбор адресов, локаций, ФИО,
  паспортных данных; «раскрытие» людей.
* Логи: процессы вызывают `kuzatuv.core.logging.setup_logging()` — фильтр и форматтер маскируют телефоны,
  Bearer-токены и секреты во всей строке записи, включая текст исключения и traceback (`log.exception`).
  Всё равно не логируй сырой текст постов, заголовки и объект настроек целиком.
* Текст ошибок/исключений, который сохраняется в БД или отдаётся наружу, пропускай через
  `kuzatuv.core.security.redact(text)` (так делает потребитель outbox для `core.outbox.last_error`).
* Секреты — только из env (`kuzatuv.core.config.get_settings()`), `SecretStr` → `.get_secret_value()`.

---

## 11. Нормализация текста — `kuzatuv.core.text`

* `normalize(text) -> NormalizedText(original, clean, flags(mixed_script, obfuscated), spans, changes)`.
  Единственная реализация в проекте — не пиши свою.
* Термины словарей сравнивай в той же форме: `normalize_term(term)`; точное вхождение по словам —
  `contains_term(normalized, term)`; нечёткое — `rapidfuzz.fuzz.partial_ratio(normalize_term(t), nt.clean)`.
* Подсветка фрагмента в исходном тексте: `nt.find_original("kazino bonus") -> (start, end)` или `nt.spans`.
* Ссылки, домены, e-mail, `@упоминания`, имена ботов в `clean` сохраняются целиком (в нижнем регистре).
* Побуквенное написание склеивается, только если ≥4 однобуквенных сегмента идут с единым разделителем и
  в регистре одного слова (`к а з и н о`, `К А З И Н О`, `к. а. з. и. н. о.`, `к.а з.и н.о`).
  Сокращения и однобуквенные слова не склеиваются и не ставят `obfuscated`: «и т. д. и т. п.», «т.е. и т.д.»,
  «и в т. ч.», «в А и Б», «а я в и».
* То же внутри одного токена: `к.а.з.и.н.о` склеивается (≥4 однобуквенных сегмента), а сокращения
  `к.м.н.`, `Ф.И.О.`, `U.S.A.`, `и.т.д.`, `к.а.з` остаются отдельными словами без `obfuscated`. Послоговое
  `ka.zi.no` склеивается, если сегментов ≥3 по 1–2 буквы, букв ≥4, регистр одного слова и в каждом сегменте
  есть гласная (`ул.д.кв` — нет).
* Символ (эмодзи, `+`, `~`, `|`, `*`) между буквами: разрыв одного слова (`каз💰ино`, `ка*зи*но` → `kazino`,
  `obfuscated`), только если один из кусков ≤3 букв и правый кусок не начинается с заглавной после строчной;
  иначе это разделитель слов (`Доставка✅Гарантия` → `dostavka garantiya`, `Internet+TV` → `internet tv`).
* `ўъ`/`ғъ` дают один апостроф: `мўъжиза` → `mo'jiza` (как и латинское `mo'jiza`).
* Известное ограничение: однобуквенный предлог перед побуквенным словом приклеивается
  («в к а з и н о» → `vkazino`); нечёткое сравнение его ловит.

---

## 12. Язык, стиль, журнал

* Тексты интерфейса и API-сообщения — на русском; данные — как есть.
* ruff: `line-length = 120`, правила `E,F,W,I,UP,B,ASYNC`; `.venv/bin/ruff format` приветствуется.
* Неясное требование — простейший вариант + `# TODO(вопрос): ...`.
* Запись для CHANGELOG — в `changelog.d/<зона>.md` (кратко: этап, что сделано). `CHANGELOG.md` собирает
  интеграция. `git commit` не делаем.
* Финальный отчёт агента: сделанные пункты ТЗ (с путями), итог pytest, что не сделано и почему, что записано
  в NOTES.md.
