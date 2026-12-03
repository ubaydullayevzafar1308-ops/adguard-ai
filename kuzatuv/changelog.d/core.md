## M0 — core

- `kuzatuv/core/`: config, db, ids (UUIDv7), events (outbox/inbox, CloudEvents 1.0, реестр, потребитель),
  ports, blob (LocalBlobStore), security (роли, hash_phone/mask_phone), logging (маскирование), text
  (normalize по 6.2), modules (автообнаружение).
- `migrations/core/core_0001_init.py`: расширение vector, схемы всех модулей, core.outbox, core.inbox.
- `tests/conftest.py`: уникальная тестовая БД на сессию, фикстуры db_session, app/client, blob_store,
  inspector_headers/admin_headers, run_outbox; `tests/core/*` — 130+ тестов.
- `docs/CONVENTIONS.md`.

## Исправления по проверке Fable — core

- logging: маскируется вся строка записи, включая текст исключения и traceback (`RedactingFormatter`,
  `exc_text`/`stack_info` в `RedactingFilter`); `redact` перенесён в `core.security` (реэкспорт в logging).
- events: `core.outbox.last_error` пишется через `redact` — без телефонов, Bearer-токенов и секретов.
- text: побуквенное написание склеивается только при едином разделителе и регистре одного слова;
  «и т. д. и т. п.», «т.е. и т.д.», «и в т. ч.», «в А и Б» больше не дают `obfuscated=True`.
- CONVENTIONS: исправлены команды alembic (`-x module=...` до `revision`), предупреждение о ручной чистке
  autogenerate; §4.3 — таблица обязательных полей `data` для всех 13 событий раздела 8.
- text (проверка Fable 6.2-22/6.2-17/6.2-02): сокращения с точками внутри токена («к.м.н.», «Ф.И.О.», «U.S.A.»,
  «и.т.д.») не склеиваются и не дают `obfuscated`; символ/эмодзи между двумя полными словами — разделитель
  («Доставка✅Гарантия» → `dostavka garantiya`), разрыв одного слова («каз💰ино») по-прежнему `kazino` +
  `obfuscated`; `ўъ` → один апостроф (`мўъжиза` → `mo'jiza`).
- tests (проверка Fable 0-11/13-03): `test_all_heads_applied` учитывает `depends_on` — проверяет, что текущие
  ревизии (`ScriptDirectory.get_all_current`) покрывают все головы; не падает после появления миграций модулей.
- modules (проверка Fable G-27): graph перед classificator в `MODULE_ORDER` — сигнал на `post.captured.v1`
  учитывает конечные домены после редиректов (`blocked_domain`) и промокоды/боты в 3+ каналах (`shared_promo_or_bot`);
  тесты порядка обработчиков в `tests/core/test_workers.py`. `EVENT_SUBSCRIBERS`: smart_search слушает
  `case.confirmed.v1`/`case.dismissed.v1`.
