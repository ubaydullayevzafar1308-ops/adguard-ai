# classificator — заметки

## Сделано (M3, M9 — признаки по OCR, M12; раздел 7.4 ТЗ)

- Таблицы `classificator.*` (`models.py`, миграция `migrations/classificator/classificator_0001_init.py`, ветка
  `classificator`, `depends_on=core_0001`; autogenerate по модулю пустой):
  - `signals`: `id, post_id, score (CHECK 0..100), status (CHECK green|yellow|red — статуса «нарушение» нет),
    rule_set_version, features jsonb, context jsonb, reason, created_at, recomputed_from (FK signals.id)`;
    индексы `(post_id, id)`, `status`, GIN `(context -> 'domains')`.
    `features` — массив `{code, weight, rule_id, rule_code, fragment, source: "text"|"ocr", bbox?, media_sha256?,
    matches: [...все вхождения с start/end или bbox...], details: {...}}`.
  - `labels`: `id, post_id, label (CHECK violation|ok), by_user, at, case_id, reason`.
  - `ocr_cache`: `media_sha256 PK, words jsonb, model, version, created_at` — OCR картинки один раз.
- Скоринг (`scoring.py`, чистые функции): ровно 9 признаков таблицы 7.4. **Веса и пороги — только из
  опубликованного набора правил knowledge** (`rule.weight`, `rule_sets.thresholds`); параметры — из `rule.params`
  (`dictionaries`, `fuzzy_threshold` = 90, `warning_dictionary`, `mark_dictionary`, `commercial_signals`,
  `domain_statuses`, `min_similarity` = 88, `min_channels` = 3, `entity_types`, `flags`, `require_all`).
  - Термины: точно по словам (`norm` из снимка = `core.text.normalize_term`), для `fuzzy=true` —
    `rapidfuzz.fuzz.partial_ratio_alignment ≥ порог` (термины от 4 символов).
  - Вход: `core.text.normalize(text_raw)` + OCR каждой картинки (`inference.service.ocr`, слова с уверенностью
    ≥ 0.5) с рамками; фрагмент признака по OCR несёт `bbox` (объединение рамок слов фразы) и `media_sha256`.
    Если термин найден и в тексте, и на картинке — основной фрагмент из текста, OCR-вхождения в `matches`.
  - `no_reklama_mark`: ссылка (кроме ссылок на свой канал / хештегов `t.me/s/<канал>?q=`), бот
    (`@…bot`, `t.me/…bot`), промокод (регулярка 7.5), цена (`120 000 so'm`, `99$`, `narxi: 150`), телефон
    (`UZ_PHONE_RE`, во фрагменте — **маска**); пометка = словарь `reklama_mark` (точно) или
    `has_reklama_mark` collector'а, но «Reklama uchun: @admin», «по вопросам рекламы» — контакт, не пометка.
  - `obfuscation` — только по тексту поста (OCR сам путает алфавиты); фрагмент — исходное слово (`к@зино`).
  - На один признак несколько правил → признак засчитывается один раз, с максимальным весом.
  - `score = min(100, Σ)`, статус `< yellow` green, `< red` yellow, иначе red.
- `service.py` (session первым аргументом, без commit):
  `recompute(s, post_id, reason=)`, `recompute_many`, `get_signal`, `get_latest_signal`, `get_latest_signals(s, ids)`,
  `get_signal_history`, `list_signals(s, status=None|str|list, min_score=None, limit, offset)` (последний сигнал
  поста), `signal_counts`, `posts_with_domain`, `posts_scored_before`, `posts_by_status`,
  `add_label(s, post_id, label, by_user, *, case_id=None, reason=None)` (`confirmed`/`dismissed` — синонимы
  `violation`/`ok`; повтор той же метки по тому же делу не дублируется), `get_labels`, `latest_labels`,
  `load_rule_set`, `clear_rule_set_cache`. DTO: `SignalOut`, `FeatureOut`, `LabelOut` (реэкспорт из service).
- Пересчёт: сигналы неизменяемы; новый сигнал → `recomputed_from` = предыдущий; если результат совпал с последним
  сигналом (версия, балл, статус, признаки, `post_deleted`) — новая строка не создаётся. Advisory-lock на пост.
  `red` → `ad.flagged.v1` (`data = {post_id, signal_id, score, rule_set_version}`, subject
  `post/<username>/<message_id>`) **только если балл или статус изменились** (нет цикла с graph).
- Обработчики (`handlers.py`): `post.captured/edited/deleted`, `creative.grouped` → пересчёт поста;
  `cluster.updated` → посты `post_ids`; `domain.status_changed` → посты, где проверялся домен (в т.ч. родительский);
  `rules.published` → сброс кэша набора + пересчёт постов, посчитанных по старой версии (env
  `CLASSIFICATOR_RESCORE_ON_PUBLISH=all|queue|none`, по умолчанию `all`; `CLASSIFICATOR_RESCORE_LIMIT=5000`);
  старые сигналы не меняются; `case.confirmed/dismissed` → пересчёт похожих постов
  (`smart_search.similar_posts`) для `similar_to_confirmed`.
- API (`api.py`): `GET /v1/signals?status=&min_score=`, `GET /v1/signals/stats`, `GET /v1/signals/{post_id}`,
  `GET /v1/signals/{post_id}/history`, `GET /v1/signals/by-id/{signal_id}`, `POST /v1/signals/{post_id}/recompute`
  (admin), `GET /v1/labels?post_id=`, `POST /v1/labels` (inspector).
- M12: `python -m kuzatuv.classificator.recalibrate [--dry-run] [--min-labels 10] [--report file.json]` —
  последняя метка поста + его последний сигнал → бинарные коды признаков → `LogisticRegression(class_weight=
  "balanced")` → `w = round(40 · max(coef, 0) / max(coef⁺))` → черновики (`knowledge.service.create_draft_rule`,
  `created_by="recalibrate"`, `status='draft'`); активные правила не меняются; признаки без данных не трогаются;
  одинаковый черновик повторно не создаётся. Отчёт печатается (и JSON при `--report`); код выхода 1 — мало данных.
- Событие `contracts/events/ad.flagged.v1.json` (пример раздела 8 проходит).
- Тесты `tests/classificator/` (приёмка 7.4: 95/red, 20/green, `к@зино`; 7.3-55/56; OCR c bbox — на фейке и
  с настоящим PaddleOCR на `banner_ocr_kazino.jpg` (`ml`); сквозной collector → сигнал; контракт с настоящим graph).

## Нужно от других

- **cases**: жёлтые сигналы (7.4 п. 2 «yellow и red попадают в очередь cases»). classificator вызывает
  `cases.service.upsert_from_signal(session, signal: SignalOut)` при появлении/изменении жёлтого сигнала
  (красные приходят событием `ad.flagged.v1`). Пожалуйста, реализуйте эту функцию (идемпотентно: создать или
  обновить дело `post_id`, `signal_id`, `priority = score × ln(views + 1)`). Альтернатива/дополнение —
  `classificator.service.list_signals(s, status=["yellow", "red"])`. Решение по делу → `classificator.service.
  add_label(s, post_id, "confirmed"|"dismissed", decided_by, case_id=case_id, reason=reason)`.
  Признаки и фрагменты для карточки — `get_signal(s, signal_id)`; цитаты — `knowledge.service.
  get_legal_texts_for_rules(s, [f.rule_id ...])`.
- **core**: порядок обработчиков одного события = `MODULE_ORDER`; сейчас `classificator` стоит перед `graph`, поэтому
  на `post.captured.v1` graph ещё не записал улики поста (конечные домены после редиректов, счётчики промокода/бота).
  Просьба поставить `graph` перед `classificator` в `kuzatuv/core/modules.py::MODULE_ORDER` (smart_search уже
  раньше). До этого признаки `blocked_domain` (по конечному домену) и `shared_promo_or_bot` досчитываются
  пересчётом на `cluster.updated.v1` / `domain.status_changed.v1`.
- **knowledge**: в словаре `gambling` термин `tikish` (uz_lat) и `тикиш` (uz_cyr) — многозначный («шить»/«ставить»):
  легальная реклама ателье «kiyim tikish» в синтетике (`syn_moda_uz-3140`) получает `forbidden_topic`.
  Предлагаю заменить на `pul tikish`, `stavka tikish`, `тикиб ютинг` (или сделать exact_only + словосочетания).
- **integration**: env (необязательные) `CLASSIFICATOR_RESCORE_ON_PUBLISH` (`all`|`queue`|`none`) и
  `CLASSIFICATOR_RESCORE_LIMIT` — можно добавить закомментированными в `.env.example`. `make demo`: сигналы
  считаются обработчиком `post.captured.v1`, ничего особого не нужно (нужен опубликованный rule_set — сиды knowledge).

## Решения и вопросы

- `similar_to_confirmed`: smart_search отдаёт 0..100; значения ≤ 1 трактуются как доля и умножаются на 100.
- В `features[].source` для `similar_to_confirmed`, `blocked_domain`, `shared_promo_or_bot` — `"text"` (ТЗ
  допускает только text|ocr), суть — в `details`.
- # TODO(вопрос): «Reklama uchun: @admin» считать пометкой рекламы? Сейчас — нет (контакт для заказа рекламы).
- # TODO(вопрос): ссылки на сайт самого канала (новостные `daryo.uz`) — коммерческий сигнал? Сейчас да (+20,
  green), исключены только ссылки на свой Telegram-канал.
- Заглушка удалённого поста без текста и картинок (`is_stub`) сигнала не получает; удалённый пост с текстом —
  новый сигнал с `context.post_deleted = true` (балл прежний).
- Без набора правил (`knowledge` не опубликовал ни одного) сигнал не считается (WARNING в лог), событие
  обрабатывается без ошибки.

## Зависимости

Новых нет: rapidfuzz, scikit-learn, numpy — уже в `pyproject.toml`/venv.
