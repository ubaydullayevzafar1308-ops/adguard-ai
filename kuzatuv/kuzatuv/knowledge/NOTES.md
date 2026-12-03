# knowledge — заметки

## Сделано (M2, раздел 7.3 ТЗ)
- Таблицы `knowledge.*` (`models.py`, миграция `migrations/knowledge/knowledge_0001_knowledge_init.py`,
  ветка `knowledge`, `depends_on=core_0001`):
  - `legal_texts`: `id, code (unique), law, article, part, text, url NOT NULL, edition_date, verified, tsv,
    created_at, updated_at`; `tsv` — `GENERATED ALWAYS AS to_tsvector('simple', law‖article‖part‖text) STORED`,
    индекс GIN `ix_legal_texts_tsv`; CHECK `url` ведёт на `lex.uz`.
  - `dictionaries (id, code unique, title)`, `dictionary_terms (id, dictionary_id FK CASCADE, term, lang ∈
    uz_lat/uz_cyr/ru, fuzzy)`, unique `(dictionary_id, lang, term)`.
  - `rules`: все поля ТЗ + `approved_at, created_at, updated_at`; CHECK статуса, веса 0..100,
    `approved_by ≠ created_by`, `active ⇒ approved_by NOT NULL`; unique `(code, version)`; частичный unique
    «одна активная версия на code».
  - `rule_sets`: `version PK, published_at, published_by, thresholds jsonb, rules jsonb, comment`;
    `rules = {"rules": [...снимок активных правил с цитатой...], "dictionaries": {code: {id, code, title,
    terms: [{term, lang, fuzzy, norm}]}}}`; `norm = core.text.normalize_term(term)`.
- Логика (`service.py`): active — только `approve_rule` (admin, другой пользователь, нужна `legal_text_id`);
  правка активного/выведенного правила = новая версия-черновик (`version+1`), утверждение новой выводит
  прежнюю (`retired`, `valid_to=now`). `publish_rule_set` — снимок действующих (`valid_from ≤ now < valid_to`)
  активных правил и всех словарей, версия `max+1` под `pg_advisory_xact_lock`, пороги из тела запроса или
  env `SCORE_YELLOW/SCORE_RED`, событие `rules.published.v1` в той же транзакции. Старые версии `rule_sets`
  не меняются (API для изменения/удаления нет).
- Поиск: `websearch_to_tsquery('simple', q)` + `ts_headline` (`<b>…</b>`), сортировка по `ts_rank`. Конфигурация
  `simple` не стеммит, поэтому при 0 результатов — повтор префиксным `to_tsquery('simple', 'слов:*')`.
- API (`api.py`): CRUD `/v1/legal-texts`, `GET /v1/legal-texts/search?q=`; CRUD `/v1/dictionaries` +
  `/v1/dictionaries/{id}/terms` (GET, POST, POST `/bulk`, PATCH, DELETE); CRUD `/v1/rules`
  (`?status=&feature=&code=`), `POST /v1/rules/{id}/approve` (admin); `POST /v1/rule-sets/publish` (admin),
  `GET /v1/rule-sets/active`, `GET /v1/rule-sets`, `GET /v1/rule-sets/{version}`.
  Чтение и черновики — любая роль; утверждение, вывод активного правила из действия, публикация — admin.
  `DELETE /v1/rules/{id}`: черновик удаляется (204), активное выводится из действия (admin, 200).
- Сиды `data/seeds/knowledge/`: `rules.json` (9 правил = таблица 7.4, у каждого `legal_text`),
  `dictionaries.json` (gambling, promises, credit, credit_warning, supplements, discount, reklama_mark; по
  15–22 термина на **каждый** из трёх языков), `legal_texts.json` (9 цитат ЗРУ-776, url lex.uz).
  `seed.py` идемпотентен (ничего не перезаписывает) и публикует rule_set v1, если наборов ещё нет.
- Событие `contracts/events/rules.published.v1.json` (required: `version`; + `published_at, thresholds,
  rules_count, dictionaries_count`), subject `rule_set/<version>`.

## G-30: многозначное «tikish/тикиш» (просьба classificator, NOTES.md:74-76)
- В `gambling` одиночные `tikish` (uz_lat) / `тикиш` (uz_cyr) заменены словосочетаниями `pul tikish`,
  `stavka tikish`, `garov tikish` / `пул тикиш`, `ставка тикиш`, `гаров тикиш` (+ уже были `tikib yuting` /
  `тикиб ютинг`): «tikish» — и «ставить», и «шить», реклама ателье «kiyim tikish» получала `forbidden_topic`.
  Максимальный partial_ratio терминов gambling на тексте ателье — 70 (< 90).
- Сид-файл: у словаря поле `retired_terms: {lang: [term]}`. `seed.py` удаляет эти термины и из уже загруженной
  БД (единственное исключение из «сид не перезаписывает правки») и, если набор уже был опубликован, а сид
  изменил словари (добавил/удалил термины или словари), публикует новую версию rule_set с порогами действующего
  набора (событие `rules.published.v1` → classificator пересчитывает сигналы, `CLASSIFICATOR_RESCORE_ON_PUBLISH`).
  Для существующего стенда достаточно `python -m kuzatuv.seed knowledge` (или `make seed`). Вручную: удалить
  термины через `DELETE /v1/dictionaries/{id}/terms/{term_id}` и `POST /v1/rule-sets/publish` (admin).
- Тесты: `tests/knowledge/test_seed_files.py` (нет одиночного tikish/тикиш, нет совпадений на рекламе ателье,
  словосочетания находятся), `tests/knowledge/test_rule_sets.py` (удаление из загруженной БД + переопубликование).

## Для соседей (classificator, cases)
- `get_active_rule_set(s) -> RuleSetOut | None` — `{version, thresholds{yellow, red}, rules[...],
  dictionaries{code: ...}}`; DTO доступны и как dict (`rs["thresholds"]["red"]`). Хелперы: `rs.weights()`,
  `rs.rule_for_feature(f)`, `rs.rules_for_feature(f)` (на признак может быть несколько правил с разными code),
  `rs.terms(code)`. Сохраняйте в сигнале `rs.version` и `rule.id` из снимка.
- `get_rule_set(s, version)` — воспроизведение старого сигнала; `get_thresholds(s)` — пороги (env, если
  набора нет); `get_active_version(s)`.
- Параметры правил (`params`), которые читает classificator: `dictionaries`, `fuzzy_threshold` (90),
  `warning_dictionary` (credit_warning), `mark_dictionary` (reklama_mark), `commercial_signals`,
  `min_similarity` (88), `min_channels` (3), `entity_types`, `flags`, `domain_statuses`, `require_all`.
  Термины с `fuzzy=false` — только точное совпадение (`core.text.contains_term`).
- Цитаты: `get_legal_text(s, id)`, `get_legal_texts(s, ids)`, `get_legal_text_for_rule(s, rule_id)`,
  `get_legal_texts_for_rules(s, rule_ids) -> {rule_id: LegalTextOut}`, `search_legal_texts(s, q)`.
  В снимке у каждого правила есть `legal_text` (цитата на момент публикации).
- Словари: `get_dictionary_terms(s, code)` (текущие термины, не снимок), `get_dictionary_by_code(s, code)`.
- recalibrate (7.4-65): `create_draft_rule(s, code=..., weight=..., created_by="recalibrate")` — черновик новой
  версии правила (остальные поля из последней версии), активные правила не меняются.
- Ошибки service: `NotFoundError` (404), `ConflictError` (409), `ForbiddenError` (403), `ValueError` (422).

## Решения
- Утверждение: в MVP пользователи = роли токенов, поэтому правило, созданное `inspector`, утверждает `admin`;
  своё правило `admin` утвердить не может (403). Сид-правила: `created_by=seed`, `approved_by=seed-approval`
  (начальный набор из таблицы 7.4 считается утверждённым при развёртывании).
- «по 15–40 терминов» трактую как 15–40 на каждый язык словаря (так считает и чек-лист 7.3-46 «по lang»).
- Публикация без порогов в теле берёт env `SCORE_YELLOW/SCORE_RED` (а не пороги прошлой версии) — как в ТЗ.
  # TODO(вопрос): наследовать пороги предыдущей версии?
- Публикация без действующих активных правил — 409.
- Удалить цитату, на которую ссылается правило, нельзя (409); словарь, упомянутый в `params` не выведенного
  правила, — тоже (409).

## Сверка цитат (7.3-54, needs_human)
Тексты выписаны с https://lex.uz/ru/docs/6052633 (ЗРУ-776 от 07.06.2022), у всех `verified=false`.
Дословные фрагменты: `zru776_st5_nedostovernaya`, `zru776_st5_nenadlezhashaya`, `zru776_st16_ch1`,
`zru776_st18_ch1`, `zru776_st35`. Изложение близко к тексту (нужна дословная цитата):
`zru776_st16_ch3`, `zru776_st43` (статья менялась в 2026 г.), `zru776_st46`, `zru776_st47`.
TODO(вопрос): юрист сверяет текст, часть и дату редакции (`edition_date` сейчас = дата закона 2022-06-07)
и ставит `verified=true` (PATCH `/v1/legal-texts/{id}`).

## Нужно от других
- core: `tests/core/test_migrations.py::test_all_heads_applied` падает при любой ветке модуля с
  `depends_on=core_0001` (так велит CONVENTIONS §7; то же у collector_0001): `alembic_version` не хранит
  `core_0001`, а `script.get_heads()` его возвращает. Нужно сравнивать с учётом зависимостей
  (например, `script.get_revisions("heads")` минус ревизии, от которых зависят другие головы).
- integration: `make seed` уже вызывает `python -m kuzatuv.seed` — knowledge подхватывается автоматически.
  Каталог сидов можно переопределить env `KUZATUV_KNOWLEDGE_SEEDS` (по умолчанию `data/seeds/knowledge`).
- classificator: подписка на `rules.published.v1` (пересчёт новых постов по новой версии) и тест приёмки
  7.3-55/56 со своей стороны: старые сигналы хранят свою `rule_set_version`.

## Зависимости
- новых нет (FastAPI, SQLAlchemy, pydantic из pyproject.toml).
