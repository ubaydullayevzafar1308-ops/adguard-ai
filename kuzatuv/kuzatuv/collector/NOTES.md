# collector — заметки модуля

Этапы M1 и M10, раздел 7.1 ТЗ; события раздела 8: публикует `post.captured.v1`, `post.edited.v1`,
`post.deleted.v1`; слушает `source.discovered.v1`.

## Устройство

| Файл | Что внутри |
|---|---|
| `parser.py` | selectolax (lexbor): `parse_channel_page` (t.me/s), `parse_embed` (`?embed=1`: found / not_found / album), `parse_views`, `has_reklama_mark`, `extract_mentions` |
| `client.py` | `TmeClient` (httpx): только `t.me/s/<u>`, `?before=`, `t.me/<u>/<id>?embed=1`; без cookies и авторизации; `RateLimiter` (TME_MAX_RPM, скользящее окно 60 с, общий для ленты/истории/embed); задержка `random.uniform(0, 3)`; 429 → 60 → 120 → 300 (потолок 300, сброс после успеха, учитывается `Retry-After`) |
| `poller.py` | `poll_due_channels(sessionmaker, *, settings, stop)` — контракт воркера `kuzatuv/workers/collector.py`; лента + история (новый канал — 2 страницы `?before=`, догон — до 5), перепроверки (30/тик), пропуски (10/тик) |
| `service.py` | публичные функции (см. ниже) |
| `handlers.py` | `source.discovered.v1` → `add_channel(source='discovered', priority='hot')`, существующий не меняется; `syn_…` (префикс синтетики, раздел 9) добавляется с `enabled=False` и не опрашивается |
| `api.py` | `GET/POST /v1/channels`, `GET/PATCH /v1/channels/{id}`, `PATCH /v1/channels` (id/username в теле), `GET /v1/posts?channel=&since=`, `GET /v1/posts/{id}`, `GET /v1/posts/{id}/checks` |
| `seed.py` | `seed(session)` → `data/seeds/collector/channels.csv` (`source='seed'`) |

## Публичные функции service (для соседей)

`get_post`, `get_posts`, `get_channel`, `get_channel_by_username`, `list_channels`, `add_channel` → `(ChannelOut, created)`,
`ingest_page_html(session, username, html, fetched_at, *, images=None, image_loader=None)`, `post_permalink`,
а также `channel_exists`, `update_channel`, `list_posts`, `get_post_checks`, `count_posts`, `normalize_username`,
`seed_channels`, `channels_due`, `mark_polled`, `posts_due_for_recheck`, `apply_embed_check`, `find_gaps`,
`resolve_gap`. DTO: `PostOut`, `ChannelOut`, `IngestReport`, `PostCheckOut`, `GapCandidate` (реэкспорт из service).

* `PostOut.media` — список sha256 картинок в BlobStore; `text_html_sha256` — сырой HTML поста в BlobStore.
* `PostOut.text_raw` — исходный текст как есть (телефоны в открытом виде есть только здесь);
  в `links` телефоны маскируются (`tel:`, `wa.me/998…`), название канала тоже.
* `PostOut.is_stub` — запись-заглушка пропуска в номерах (текста нет, `deleted_from/deleted_to` — интервал).
* Для синтетики/`make demo`: `ingest_page_html` без сети; картинки можно положить в HTML как
  `background-image:url('data:image/png;base64,...')` или передать `images={url: bytes}`.

## Решения и допущения

* `channels.username` хранится в нижнем регистре без `@` (username Telegram регистронезависим).
* `has_reklama_mark`: `#reklama`, `reklama`, `реклама`, `#ad` — по словам после `core.text.normalize`
  (`ad` без решётки и внутри слов не считается).
* Сверх ТЗ в `posts`: `media_group_ids` (jsonb; id элементов альбома — в ленте t.me/s альбом виден одним постом,
  остальные id — не пропуски) и `is_stub` (bool).
* `deleted_from` при «Post not found» = последняя успешная проверка (`ok/edited/album`) или `last_seen_at`;
  `deleted_to` = время текущей проверки. Для пропуска — `published_at(a)` / `published_at(b)`.
* Перепроверка: точка `published_at + 1/24/48 ч` «наступила», если она `<= now` и позже последней проверки
  (или `first_seen_at`). Посты, увиденные позже точки, по ней не проверяются.
* Пропуск шире 20 id подряд — не загруженная история, embed не проверяем.
* `post.deleted.v1` для заглушки пропуска публикуется с `stub: true` (поста в системе не было — слушателям
  нечего пересчитывать).
* `edited` при embed-перепроверке имеет приоритет над `album` (если текст альбома изменился — `edited`).
* `# TODO(вопрос)`: служебные сообщения канала (закреп, смена фото) в t.me/s не показываются, а embed отвечает
  на них «Post not found» → они будут помечены как удалённые пропуски.
* `# TODO(вопрос)`: картинки качаются с CDN Telegram (`*.telesco.pe`, `*.cdn-telegram.org`) со своим лимитом
  120/мин и не входят в `TME_MAX_RPM` (иначе первичный сбор 50 каналов с картинками занимает часы).

## Зависимости

Новых нет: httpx, selectolax, APScheduler, respx — уже в `pyproject.toml`.
selectolax ≥ 1.0: используется только backend `selectolax.lexbor` (`selectolax.parser`/modest удалён).

## Нужно от других

* integration: `alembic check` в `migrations/env.py` не загружает модели (`_is_autogenerate()` смотрит только
  `cmd_opts.autogenerate`), поэтому `alembic -x module=collector check` ложно показывает «remove_table».
  Предложение: загружать модели и для команды `check`.
* core: `tests/core/test_migrations.py::test_all_heads_applied` падает (ожидает `core_0001` в `alembic_version`),
  хотя миграции применены: ревизии модулей с `depends_on="core_0001"` (так велит CONVENTIONS §7) поглощают
  `core_0001` в таблице версий. Воспроизводится и без collector (только knowledge). Тест нужно сравнивать с
  «все ревизии применены» (`alembic current`/`get_revisions`), а не с `get_heads()`.
* integration: применить миграцию `collector_0001` к общей БД (`make migrate`) и пересобрать образ
  `worker-collector`, чтобы воркер подхватил `kuzatuv.collector.poller`.
* frontend: интервал удаления виден в `GET /v1/posts` и `GET /v1/posts/{id}` (`deleted_from`, `deleted_to`,
  `is_stub`), история проверок — `GET /v1/posts/{id}/checks`.

## Исправление (9-26 / G-24)

- `handlers.on_source_discovered`: username с префиксом `syn_` (зарезервирован синтетикой) добавляется с
  `enabled=False` — краулер не ходит на настоящий `t.me/s/syn_…`; существующие каналы по-прежнему не меняются.
  Просьба synthetic_sandbox (NOTES.md, раздел «collector») выполнена.
  Тесты: `test_synthetic_channel_added_disabled_and_not_polled`, `test_is_synthetic_username`.
