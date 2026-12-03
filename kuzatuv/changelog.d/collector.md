## M0 (G-03) — collector

- `kuzatuv/workers/collector.py`: точка входа `python -m kuzatuv.workers.collector` — `setup_logging()`,
  планировщик APScheduler (тик раз в 60 с, `max_instances=1`, `coalesce`), тик вызывает
  `kuzatuv.collector.poller.poll_due_channels(sessionmaker, *, settings, stop)` (поллер — этап M1);
  без модуля/каналов процесс не завершается, ошибки тика только логируются; SIGTERM/SIGINT —
  корректная остановка (ожидание текущего тика до 30 с), код выхода 0. Сервис `worker-collector`
  в compose больше не перезапускается.
- `tests/collector/test_worker.py`: 10 тестов (настройки задания, тик без модуля, контракт поллера, ошибки,
  остановка с ожиданием/отменой, реальный процесс + SIGTERM).

## M1 — collector: парсер t.me/s, сохранение, планировщик, лимиты

- Таблицы `collector.channels`, `collector.posts`, `collector.post_checks` (миграция `migrations/collector/collector_0001`):
  все поля 7.1, unique `(channel_id, message_id)`, CHECK для `priority`/`source`/`result`; сверх ТЗ —
  `posts.media_group_ids` (альбомы) и `posts.is_stub` (заглушка пропуска).
- `kuzatuv/collector/parser.py` (selectolax/lexbor): `data-post`, время, текст (с переносами, без цитаты ответа),
  просмотры (`61.1K` → 61100), все href (текст, превью, кнопки, «переслано из»), упоминания (`@user`, `t.me/user`),
  картинки из `background-image` (без эмодзи/аватарок, поддержка `data:`), альбомы, шапка канала.
- `kuzatuv/collector/service.py`: `ingest_page_html` — HTML поста и картинки сразу в BlobStore (SHA-256), строка
  `posts`, `post.captured.v1` в той же транзакции; повтор — без дублей, обновляет `views`/`last_seen_at`; смена
  `text_sha256` → новая версия HTML, `edited_at`, `post.edited.v1`; `has_reklama_mark` после нормализации;
  `gap_after_min`; телефоны в `links`/названии маскируются. Публичные функции по CONVENTIONS §3.2.
- `kuzatuv/collector/client.py`: только `t.me/s`, `?before=`, `?embed=1`, без cookies/авторизации; общий
  `TME_MAX_RPM`, задержка 0–3 с, 429 → 60/120/300 с (сброс после успеха), один повтор при сетевой ошибке;
  картинки — только с CDN Telegram.
- `kuzatuv/collector/poller.py`: `poll_due_channels` для воркера (hot/cold по `POLL_HOT_MINUTES`/`POLL_COLD_MINUTES`,
  выключенные не опрашиваются, история `?before=`, отметка `last_polled_at`).
- API: `GET/POST /v1/channels`, `GET/PATCH /v1/channels/{id}`, `PATCH /v1/channels`, `GET /v1/posts?channel=&since=`,
  `GET /v1/posts/{id}`, `GET /v1/posts/{id}/checks`. Подписка `source.discovered.v1` → канал `discovered`/`hot`.
- Сид `data/seeds/collector/channels.csv`: 54 реальных публичных канала Узбекистана (каждый проверен запросом
  t.me/s); схемы `contracts/events/post.{captured,edited,deleted}.v1.json`.
- Фикстуры: реальные `t.me/s/daryo` (20 постов), `t.me/s/uzreport` (альбомы), embed найден / Post not found / альбом.
- Тесты `tests/collector/`: 107 (парсер, сервис, клиент с respx, тик опроса, API, обработчик, воркер).
- Ручной smoke 2026-12-03 (не в тестах, отдельная временная БД, `TME_MAX_RPM=20`, без истории): 3 тика по 54
  каналам сида — 54/54 опрошены, посты у 54/54, 934 поста, 799 с картинками в BlobStore, 16 с пометкой рекламы,
  дублей `(channel_id, message_id)` — 0, `post.captured.v1` = 934 (без повторов); 429 не было; 2 обрыва соединения
  (ReadError) в 1-м тике — каналы догружены следующим тиком (после этого добавлен повтор). Найдено: у части каналов
  `data-post` идёт под основным username (`mashina_bozori` → `moshinabozor`) — исправлено, такие посты принимаются.
  Время тика: 472 с (первичный сбор с картинками), 193 с (повторный).

## M10 — collector: перепроверки и удаления, пропуски в ID

- Перепроверки через 1/24/48 ч (`service.posts_due_for_recheck`) запросом `t.me/<u>/<id>?embed=1`; каждая пишет
  `post_checks` (`ok`/`edited`/`deleted`/`album`); «Post not found» → `deleted_from` (последняя успешная проверка)
  / `deleted_to` (текущая) + `post.deleted.v1`; медиа-группа в ответе → `album`, не удаление; правка → `post.edited.v1`.
- Пропуски `a < k < b` (`service.find_gaps`, с учётом альбомов): embed для `k`; не найден → заглушка `posts`
  (`is_stub`, `deleted_from = published_at(a)`, `deleted_to = published_at(b)`) + `post.deleted.v1` (`stub: true`);
  найден → обычный новый пост; альбом → id добавляются к посту-альбому.
- Smoke: 30 пропусков проверено embed, все «Post not found» → 30 заглушек с интервалом; 2 перепроверки `ok`.

## Исправление (7.1-34)

- `t.me` убран из `IMAGE_HOST_SUFFIXES`: картинки на хосте t.me больше не качаются через отдельный лимит картинок
  в обход `TME_MAX_RPM`, задержки 0–3 с и пауз на 429; тест `test_image_on_tme_host_not_fetched_bypassing_tme_limiter`.
- collector: найденные через `source.discovered.v1` синтетические каналы `syn_…` добавляются отключёнными и не опрашиваются на t.me (9-26).

## Потоки (3 декабря 2026)

- `GET /v1/sources`, `PATCH /v1/sources/{code}` (роль inspector), таблица `collector.source_switches`: выключенный Telegram не опрашивается, выключенные «Сайты» не проверяют ссылки новых постов. Instagram не подключён.
