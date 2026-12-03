# core — заметки

## Сделано (M0)
- `config.py`, `db.py` (Base, SessionDep, session_scope, MODULE_SCHEMAS), `ids.py` (UUIDv7), `events.py`
  (outbox/inbox, CloudEvent, HandlerRegistry, process_batch/drain/run_consumer, каталог событий раздела 8),
  `ports.py`, `blob.py`, `security.py`, `logging.py`, `text.py`, `modules.py` (автообнаружение).
- `migrations/core/core_0001_init.py`, `tests/conftest.py`, `tests/core/`, `docs/CONVENTIONS.md`.

## Решения
- В `core.outbox` добавлена колонка `source` (text, default 'kuzatuv') — нужна для поля CloudEvents `source`;
  остальные поля строго по 6.1. Частичный индекс `ix_outbox_pending (id) WHERE processed_at IS NULL`.
- «Пропуск после 5 попыток»: событие остаётся с `processed_at IS NULL`, `attempts = 5`, `last_error`;
  выборка потребителя — `processed_at IS NULL AND attempts < 5` (иначе мёртвое событие нельзя отличить
  от успешного).
- Пачка событий — одна транзакция; каждый обработчик — SAVEPOINT вместе с записью inbox. Если обработчик
  ломает соединение, пачка откатывается и события обрабатываются по одному (ядовитое событие получает
  попытку в отдельной транзакции).
- Роли не иерархичны (admin не может принимать решение по делу — раздел 2 ТЗ).
- UUIDv7 реализован в `core/ids.py` без внешней зависимости.
- MinioBlobStore не реализован (в ТЗ «если успеем»; MinIO вне MVP) — TODO после MVP.

## Исправления по проверке Fable
- 0-11/13-03: `test_all_heads_applied` сравнивает `script.get_all_current(alembic_version)` ⊇ `get_heads()` (ревизии
  модулей с `depends_on="core_0001"` поглощают `core_0001` в `alembic_version`); просьбы collector/knowledge выполнены.
- `redact` теперь в `core.security` (logging реэкспортирует); маскирует и traceback; `last_error` outbox маскируется.
- `_merge_spelled`: единый разделитель + регистр одного слова + исключение сокращений «т. д./т. п./т. е./т. к./т. ч.»
  и групп только из однобуквенных слов.
- CONVENTIONS §4.3 — контракт полей `data` событий; §7 — исправлены команды alembic.
- CONVENTIONS §7 — убрана оговорка о неисправном фильтре `-x module`; описано фактическое поведение
  `include_name` + `include_object` в `migrations/env.py` (фильтр исправлен интеграцией).
- text (6.2-22): внутри токена склейка только по правилам разрядки (≥4 однобуквенных сегмента) или послогово
  (≥3 сегмента по 1–2 буквы, ≥4 букв, гласная в каждом сегменте); сокращения «к.м.н.», «U.S.A.» — отдельные слова.
- text (6.2-17): символ So/Sk/Sm/INNER_NOISE между буквами склеивает слово, только если один из кусков ≤3 букв
  и нет перехода строчная→Заглавная; иначе — пробел, `obfuscated=False`.
- text (6.2-02): `ъ` после `ў`/`ғ` (уже давших апостроф) не добавляет второй апостроф; `''` схлопывается.
- modules (проверка Fable G-27, 7.4-10/7.4-24/8-38; просьба classificator): `MODULE_ORDER` = collector, knowledge,
  inference, smart_search, graph, classificator, cases, integrator — обработчики graph на `post.captured.v1` идут
  раньше classificator (улики поста готовы к расчёту сигнала). CONVENTIONS §4.2 и таблица §6 обновлены.
- events (просьба smart_search): `EVENT_SUBSCRIBERS[case.confirmed.v1 / case.dismissed.v1]` += `smart_search`;
  `post.captured.v1` — («smart_search», «graph», «classificator»).

## Нужно от других
- integration: контракт-тест `contracts/events/<type>.json` — сверять `required` с таблицей CONVENTIONS §4.3.

## Зависимости
- только из pyproject.toml (раздел 3 ТЗ)
