# Kuzatuv — ход работ (ведёт контролёр, Fable 5.2)

## Раунд: ворота «Волна B (M3, M4, M7, M9, M12)», раунд 1/3 — 3 декабря 2026

**Вердикт: off_track.** Модули classificator, smart_search, graph написаны полностью, без заглушек; юнит-приёмка 7.2, 7.4, 7.5 проходит, тесты зелёные. Но в настоящем конвейере, где работают все модули сразу, приёмка M4 не выполняется: `make demo` на синтетике даёт 1 кластер вместо 3. Кроме того, сигнал нового поста считается раньше, чем graph записал его улики, и `blocked_domain` / `shared_promo_or_bot` теряются. Пробелов 6: 1 blocker, 3 major, 2 minor.

### Что запускалось

| Проверка | Итог |
|---|---|
| `.venv/bin/pytest -q` | 961 passed, 20 skipped, 0 failed (skip: 10 — cases/integrator ещё нет, 10 — `tests/sandbox/test_live.py` без запущенной песочницы) |
| `ruff check .`, `ruff format --check .`, `make audit` (pip-audit) | чисто (172 файла), уязвимостей нет |
| `pytest tests/smart_search/test_ml_acceptance.py tests/classificator/test_ocr_real.py tests/quality` | 30 passed, 0 skipped — настоящие PDQ, CLIP, PaddleOCR |
| стек с нуля из чистой копии кода (`docker compose up -d --build`, `WITH_ML=1`, проект `kuzatuv_auditb`, порты 5435/8011) | exit 0, все сервисы healthy, миграции всех модулей применены |
| `python -m kuzatuv.demo` в `worker-pipeline` (настоящие песочница, OCR, CLIP) | 152 события, ошибок 0, **7 мин 19 с**; сигналы: 12 red, 18 yellow, 61 green; группы креативов: 3 (10/9/8 постов); зеркало `luckyspin-win.example` найдено, скриншоты у 19 доменов; **кластеров 1 (сеть A), ожидалось 3** |
| повторный `make demo` | 0 событий, дамп БД идентичен первому (кроме счётчика `collector.channels_id_seq`) |
| `POST /v1/clusters/rebuild` (admin) | 3 кластера, каналы совпадают с manifest, шум не склеен, гипотезы operator/operator/intermediary — алгоритм graph верен, не хватает затравки |
| баллы сетей в `make demo` | A: 60–100 red; B: 55 yellow (`no_reklama_mark` 20 + `promise` 20 + `shared_promo_or_bot` 15); C: 45 yellow (20 + 15 + `supplement_discount` 10) |
| порядок обработчиков `post.captured.v1` (скрипт в стеке аудита) | новый пост со ссылкой `adhub.example/go/vitamax/` при заблокированном `vitamax.example`: сигнал 20 green, улики graph `final_domains=[vitamax.example]`, ручной пересчёт → 60 red. Три новых канала с промокодом `AUDIT99`: у всех 20 green, после пересчёта 35 с `shared_promo_or_bot` |
| пример плана 7.4 сквозным прогоном | `case.confirmed.v1` по посту сети A → `syn_qiziqarli/492`: 95 red (`forbidden_topic` 40 + `similar_to_confirmed` 35 + `no_reklama_mark` 20), сходство 95.49 |
| M9 в контейнере | сигнал поста с баннером: `forbidden_topic`, `source=ocr`, фрагмент KAZINO, `bbox [46,198,469,295]`, `media_sha256` |
| M12 в контейнере | `python -m kuzatuv.classificator.recalibrate`: без меток — «недостаточно»; 61 метка → отчёт с весами 0–40, 7 черновиков `status=draft`, `created_by=recalibrate`; активные правила и набор v1 не изменены; повтор — «такой черновик уже есть» |
| API (curl, 11 путей) | без токена и с неверным — 401; `clusters?min_confidence=0.99` → `[]`; `domains?status=mirror`; экспорт csv и xlsx (открывается openpyxl); `search/image` (multipart) — обрезка находит кампанию, 96.2 «та же кампания»; не-картинка → 422; `search/text?q=к@зино` → `kazino`; `creative-groups/1`; 404 для несуществующих; `rebuild` инспектором → 403; `requests/{id}/send` админом → 403, инспектором → домен `requested` + `domain.status_changed.v1` |
| телефоны и токены | в таблицах graph, classificator, smart_search, в `core.outbox`, в логах demo и api — нет; в `graph.nodes` только HMAC, в API — маска |
| схема БД | `image_index.pdq bit(256)`, `clip vector(512)`; CHECK на 9 типов узлов, статусы доменов, адресатов, `signals.status` ∈ green/yellow/red, `labels.label` ∈ violation/ok |
| grep запретов | чужие `models.py` не импортируются (соседи — через `service`), LLM/AI API нет, заглушек и `NotImplementedError` нет |

### Статус пробела волны A

| № | Статус | Чем проверено |
|---|---|---|
| G-25 | закрыт | README и CHANGELOG описывают рабочий OCR; `tests/integration/test_docs_state.py` |

### Пробелы волны B (раунд 1)

| № | Owner | Severity | ID | Суть |
|---|---|---|---|---|
| G-26 | synthetic_sandbox | blocker | 13-09, 7.5-103, 9-27 | В настоящем конвейере синтетика даёт 1 кластер вместо 3: реклама сетей B и C набирает 55 и 45 (yellow), `ad.flagged.v1` не публикуется, graph не получает затравку. Тест `tests/graph/test_synthetic.py` зелёный только потому, что сам публикует `ad.flagged.v1` для B и C |
| G-27 | core | major | 7.4-10, 7.4-24, 8-38 | `MODULE_ORDER` ставит classificator перед graph: на `post.captured.v1` сигнал считается до записи улик поста. Пост с редиректом на заблокированный домен остаётся green (20 вместо 60), `shared_promo_or_bot` у третьего канала не срабатывает; пересчёта потом никто не вызывает |
| G-28 | integration | major | 11-23 | Нет интеграционного теста со всеми готовыми модулями на синтетике (реестр `build_registry`, без эмуляции событий) — поэтому G-26 и G-27 не пойманы |
| G-30 | knowledge | major | 7.3-62 | В словаре `gambling` термины `tikish` / `тикиш` («шить»): легальная реклама ателье с пометкой `#reklama` (`syn_moda_uz/3137`) получает `forbidden_topic` 40 и попадает в yellow |
| G-29 | integration | minor | 13-22, 13-23, 13-26, 13-28, 13-31 | В `CHANGELOG.md` нет записей M3, M4, M12; записи M7 и M9 — только про inference. Необязательные переменные модулей не описаны в `.env.example` |
| G-31 | graph | minor | 7.5-114 | Черновик запроса: «Кому: Регистратор домена домена …»; строка «(зеркало заблокированного: —)» у доменов, которые не зеркала; статус домена по-английски |

### Замечания (не пробелы ворот)

- `make demo` идёт 7 мин 19 с: каждая новая ссылка ждёт песочницу 10 с, OCR одной картинки выполняется тремя модулями (в graph без кэша).
- Основной стек (`kuzatuv-*`) работает на образе до волны B: в его БД нет схем classificator, smart_search, graph. Нужен `make up` (для демо с картинками — `WITH_ML=1`).
- По умолчанию `WITH_ML=0`: без CLIP картинки не индексируются, группы — только по тексту.
- Просьба smart_search к core (подписка на `case.confirmed/dismissed` в `EVENT_SUBSCRIBERS`) не выполнена; подписка в `handlers.py` есть и работает.
- `collector.channels_id_seq` растёт при каждом повторном `make demo` (95 → 189) — расход номеров на upsert.
- `kuzatuv/demo.py:3-5` — докстринг «Каркас этапа M0» и `TODO(интеграция)` устарели.
- Порядок раздела 13: сделаны M0–M4, M7–M10, M12; M5, M6, M11 не начаты — порядок волн не нарушен.

### Требуют человека

- 7.3-54: сверка 9 цитат ЗРУ-776 на lex.uz (`PATCH /v1/legal-texts/{id}`), инструмент готов.
- 7.8-02 / 3-16: источник ONNX-моделей Xattot; до тех пор работает PaddleOCR.
- 12-01..12-05: ответы ментора. 12-01 — список заблокированных доменов (сейчас в сиде один синтетический); 12-03 — показ масок телефонов (`SHOW_PHONE_MASK`).
- 9-22, 11-21: показ реальных данных и разметка 100 постов — инструменты на будущих этапах.
- `TODO(вопрос)` в коде волны B: считать ли «Reklama uchun: @admin» пометкой; коммерческая ли ссылка на сайт самого канала; порог «сильного ребра» BFS 0.5; агрегат уверенности кластера; `resolution=0.5` у Louvain; `MIN_TEXT_WORDS = 6`.

### Итог по пунктам

Всего 837 пунктов (добавлены 7.3-62, 7.5-114, 8-38, 9-27, 11-23): done 602, partial 17, missing 210, needs_human 8. Пункты волны B: done, кроме перечисленных в таблице пробелов.

---

## История: ворота «Волна A (M1, M2, M10, inference, синтетика, M8)», раунд 3/3 — 3 декабря 2026

**Вердикт: off_track (остался один мелкий пробел документации).** Все 4 пробела раунда 2 (G-21…G-24) закрыты в коде и перепроверены прогоном: образ `WITH_ML=1` пересобран из текущего кода — OCR в контейнере linux/arm64 без сети распознаёт баннер, рамки слов в пикселях исходной картинки; синтетические каналы из `source.discovered.v1` добавляются выключенными. Тесты зелёные. Код collector, knowledge, inference, синтетики и песочницы — без замечаний. Остался G-25 (integration, minor): `README.md` и `CHANGELOG.md` по-прежнему утверждают, что OCR в образе на машине демо отключён, исправления раунда 2 не сведены в `CHANGELOG.md`.

### Что запускалось

| Проверка | Итог |
|---|---|
| `.venv/bin/pytest -q` (без переменных окружения) | 645 passed, 39 skipped, 0 failed. Skip: 20 — подписки ещё не созданных модулей, 9 — схемы событий будущих модулей, 10 — `tests/sandbox/test_live.py` без запущенной песочницы (прогнаны отдельно). OCR-тесты больше не пропускаются |
| `ruff check .` / `ruff format --check .` | чисто (115 файлов) |
| `env -u KUZATUV_PADDLE_LANG pytest tests/quality tests/inference tests/collector/test_handlers.py -rs` | 118 passed, 0 skipped |
| реальный OCR локально без env | `paddleocr 3.7.0`, `lang=ru`, `cpu_threads=8`; KAZINO (46,198,469,295), BONUS (63,392,256,450), 200% (294,392,449,450) — совпадает с истинной строкой (63,392,449,450) |
| образ с инференсом, собран заново из текущего кода (`docker build --build-arg WITH_ML=1`, linux/arm64) | сборка exit 0, в логе сборки «OCR работает: paddleocr 3.7.0: KAZINO BONUS 200%»; `docker run --rm --network none … check_inference.py --require-ocr` → exit 0 под пользователем `kuzatuv`; `download_weights --check --skip-ocr` → exit 0; `service.available()` = все True; те же рамки, что локально; с `--cpuset-cpus 0-1` (2 ядра) и с `OMP_NUM_THREADS=1` — тоже работает |
| стек с нуля из чистой копии текущего кода (`docker compose up -d --build`, проект `kuzatuv_audit3`, порты 5434/8010) | exit 0; все сервисы Up/healthy, migrate Exited(0); `/health` 200; сид дважды: 54 канала, 9 цитат, 7 словарей (340 терминов), 9 правил, набор v1; повтор — 0 добавлено |
| collector на реальном t.me (воркер стека аудита, 27 мин) | 54/54 канала опрошены, 172 страницы `t.me/s`, 2778 постов, 2368 с картинками, 53 с пометкой рекламы; дублей `(channel_id, message_id)` — 0; 30 заглушек с интервалом `deleted_from/deleted_to` + 30 `post.deleted.v1`; `post_checks`: deleted 30, ok 2; 429 не было; Traceback — 0; outbox: 2869 `post.captured.v1`, все обработаны, ошибок 0 |
| `source.discovered.v1` с `syn_profit_signals`, `@SYN_Upper_bot`, `https://t.me/s/syn_via_url` (опубликовано вручную) | 3 канала `source=discovered, priority=hot, enabled=false`; запросов воркера к `t.me/s/syn_…` — 0; `last_polled_at` пусто (G-24 закрыт) |
| `python -m kuzatuv.demo` в `worker-pipeline`, дважды | 20 каналов `syn_…` (enabled=false), 91 пост, 91 событие обработано, ошибок 0; повтор — 0 новых |
| API (curl) | 8 путей без токена и с неверным токеном — 401 (16/16); `/health`, `/docs` — 200; `/v1/rule-sets/active` = v1, пороги 30/60, 9 правил с весами таблицы 7.4 и ссылками на статьи; неизвестный признак → 422; approve и publish инспектором → 403; approve без `legal_text_id` → 422; publish админом → v2, v1 неизменен, `rules.published.v1` обработано; поиск по законам с `<b>…</b>`; удалённый пост: `GET /v1/posts/{id}` с `deleted_from`/`deleted_to`, `is_stub=true`; `GET /v1/posts?channel=daryo&since=` работает |
| песочница, настоящий Chromium | `tests/sandbox/test_live.py` против контейнера свежего образа — 10/10 passed; из `worker-pipeline`: `go.fastprofit.example` → `https://fastprofit.example/start/`, скриншот PNG, цепочка переходов, 10,09 с; `postgres:5432`, `127.0.0.1`, `169.254.169.254`, `file://` → 422 |
| сети docker | sandbox не резолвит `postgres`, `api`, `worker-collector`; api не резолвит `sandbox`; порт 8100 на хост не опубликован |
| синтетика | `make_synthetic.py --check` — файлы совпадают с генерацией; 20 каналов, 3 сети, 10 шумовых, 1 заблокированный домен + 1 зеркало, 26 лендингов |
| grep запретов (чужие `models.py`, LLM/AI API, telethon/pyrogram/Instagram, `NotImplementedError`/заглушки, токены в логах стека) | пусто |

### Статус пробелов раунда 2

| № | Статус | Чем проверено |
|---|---|---|
| G-21 | закрыт | `ocr.paddle_cpu_threads()` = min(ядер, 8), env `KUZATUV_OCR_THREADS`, не больше `OMP_NUM_THREADS`; пересобранный образ: `--require-ocr` exit 0 при 8 и при 2 ядрах |
| G-22 | закрыт | умолчание `ru`, `cyrillic → ru`; pytest без env — OCR-тесты не skip; в причине отказа — текст исключения |
| G-23 | закрыт | `use_doc_orientation_classify=False, use_doc_unwarping=False`; рамки BONUS/200% совпадают с надписью; `tests/inference/test_ocr_banner_real.py` (IoU ≥ 0.5 для KAZINO, BONUS, 200%) |
| G-24 | закрыт | `collector/handlers.py`: `syn_…` → `enabled=False`; тесты `test_handlers.py`; прогон в стеке аудита |

### Пробелы волны A (раунд 3)

| № | Owner | Severity | ID | Суть |
|---|---|---|---|---|
| G-25 | integration | minor | 7.8-20 (ТЗ 0 п. 6) | `README.md:62-65` («Известное ограничение (linux/arm64…): … Пока адаптер inference не передаёт `cpu_threads`, в таком образе OCR отключается проверкой выше») и `CHANGELOG.md:35-36` («до передачи `cpu_threads` адаптером inference OCR в таком образе отключается проверкой сборки») устарели: адаптер передаёт `cpu_threads`, в образе `WITH_ML=1` на linux/arm64 OCR работает (проверено пересборкой). В `CHANGELOG.md` нет записи об исправлениях раунда 2 из `changelog.d/inference.md` (последний пункт: PaddleOCR 3.x без UVDoc, `cpu_threads`, язык `ru`) и `changelog.d/collector.md` (последняя строка: `syn_…` из `source.discovered.v1` — отключёнными). В `kuzatuv/integration/NOTES.md` раздел «Нужно от других (после проверки 7.8)» — все три просьбы к inference выполнены, пометить закрытыми. Исправить: переписать абзац README (OCR в образе работает; `KUZATUV_OCR_THREADS` — необязательная переменная, можно добавить закомментированной в `.env.example`), поправить запись M9 в CHANGELOG и добавить короткую запись об исправлениях; основной стек пересобрать (`make up`), чтобы он шёл на текущем образе |

### Замечания (не пробелы ворот)

- Основной стек (`kuzatuv-*`) работает 3 часа на образе до исправлений; образ `kuzatuv-k-ml:latest` тоже собран до правки OCR (в нём `ocr()` → `[]`). После G-25 — `make up` заново, для демо с инференсом `WITH_ML=1`.
- `Dockerfile`: по умолчанию `OCR_REQUIRED=0` — сломанный OCR молча удаляется из образа. На машине демо OCR сейчас работает; для сборки демо-образа надёжнее `--build-arg OCR_REQUIRED=1`.
- Первичный сбор 54 каналов — около 27 минут; hot-интервал 15 мин на первом круге не выдерживается. Логгер `httpx` на INFO печатает URL каждой картинки.
- `7.8-16`: образ с инференсом проверен только на linux/arm64 (машина демо); amd64 не проверялся.
- `has_reklama_mark` срабатывает на подписи «Reklama uchun: @admin» (буква 7.1 п. 4) — вопрос к классификатору/ментору.
- Служебные сообщения канала выглядят как пропуски и помечаются удалёнными (`TODO(вопрос)` в `kuzatuv/collector/NOTES.md`).
- Песочница не проверяет DNS-имена, которые резолвятся в частные адреса (`TODO(вопрос)`).
- `kuzatuv/demo.py:4` — `TODO(интеграция):` вместо `TODO(вопрос):` (FIN).
- Порядок раздела 13: M0 закрыт; сделаны M1, M2, M8, M10 и заготовки inference/синтетики для M4/M7/M9; модулей M3–M7, M11 ещё нет — порядок не нарушен.

### Требуют человека

- 7.3-54: сверить на lex.uz 9 цитат ЗРУ-776 (`https://lex.uz/ru/docs/6052633`), заменить пересказы дословным текстом, проставить `verified=true` (`PATCH /v1/legal-texts/{id}`). Инструмент готов.
- 7.8-02 / 3-16: источник ONNX-моделей Xattot (URL и SHA-256 архива с `det.onnx`, `rec.onnx`, `dict.txt`) — публичного пакета нет; build-arg `XATTOT_MODEL_URL`/`XATTOT_MODEL_SHA256` готовы, до тех пор работает запасной PaddleOCR.
- 12-01..12-05: ответы ментора (12-02 — пороги меняются без правки кода).
- 9-22, 11-21: правило показа реальных данных и ручная разметка 100 постов — инструменты на будущих этапах.

### Итог по пунктам

Всего 832 пункта (добавлен 7.8-20). Пункты волны A: done — все, кроме 7.8-20 (G-25, integration, minor), 7.8-02/3-16 (нужны модели Xattot — человек), 7.3-54 (needs_human) и 13-16 (partial: collector и API готовы, показ на фронте — M6).

---

## История: ворота «Волна A (M1, M2, M10, inference, синтетика, M8)», раунд 2/3 — 3 декабря 2026

**Вердикт: off_track.** Все 7 пробелов раунда 1 (G-14…G-20) закрыты и перепроверены прогоном; тесты зелёные (`make test` exit 0). collector, knowledge, песочница и синтетика — без замечаний, кроме одного мелкого (G-24). Остаются 3 пробела в `kuzatuv/inference/ocr.py` (запасной OCR PaddleOCR): в образе с инференсом на машине демо OCR отключён (G-21), умолчание языка не существует в закреплённой версии (G-22), рамки слов не в координатах исходной картинки (G-23).

### Что запускалось

| Проверка | Итог |
|---|---|
| `.venv/bin/pytest -q` | 609 passed, 43 skipped, 0 failed. Skip: 21 — подписки ещё не созданных модулей, 9 — схемы событий будущих модулей, 10 — `tests/sandbox/test_live.py` без запущенной песочницы (прогнаны отдельно), 3 — реальный OCR (`paddle: ошибка загрузки` без env, см. G-22) |
| `make test` (ruff + pip-audit + pytest, Makefile задаёт `KUZATUV_PADDLE_LANG=ru`) | exit 0: 613 passed, 39 skipped; pip-audit чисто |
| `ruff check .` / `ruff format --check .` | чисто (114 файлов) |
| `mypy kuzatuv` (не блокирует) | 1 ошибка: `kuzatuv/demo.py:53` unused type: ignore |
| стек с нуля из чистой копии (`docker compose -p kuzatuv_audit up -d --build`, `.env` = `.env.example` + порты 5434/8010, пустые тома) | все сервисы Up/healthy, migrate Exited(0); `/health` 200; сиды: 54 канала, 9 цитат, 7 словарей (340 терминов), 9 правил, набор v1 |
| `python -m kuzatuv.demo` в `worker-pipeline`, дважды | 20 каналов `syn_…` (все `enabled=false`), 91 пост, 91 `post.captured.v1` обработано без ошибок; повтор — 0 новых |
| collector на реальном t.me (воркер стека аудита, ~26 мин) | 54/54 канала опрошены, 162 страницы, 2778 постов, 2366 с картинками, 53 с пометкой рекламы; дублей `(channel_id, message_id)` — 0; `post.captured.v1` 2869 на 2869 разных постов, все обработаны; 429 не было; второй тик — 11 каналов, 0 новых постов; пропуски: 20 заглушек с интервалом + 20 `post.deleted.v1`; запросов к `syn_…` из `load()` — 0; заглушек/удалений в синтетических каналах — 0 (G-15 закрыт) |
| `source.discovered.v1` с `username=syn_profit_signals` (опубликовано вручную в стеке аудита) | канал добавлен `enabled=true, hot`; воркер: `GET https://t.me/s/syn_profit_signals … 302` (G-24) |
| knowledge через API (curl) | без токена и с неверным токеном 401 на всех путях; `/v1/rule-sets/active` = v1, пороги 30/60, 9 правил с весами таблицы 7.4 и ссылками на статьи, 7 словарей; `status=active` при создании → 422; вес 500 → 422; неизвестный признак → 422; approve автором-инспектором → 403; approve админом → active; publish инспектором → 403; publish админом → v2 (10 правил), v1 неизменен; `rules.published.v1` в outbox и обработано; поиск по законам с `<b>…</b>`, инъекция в `q` безвредна |
| песочница, настоящий Chromium (`tests/sandbox/test_live.py`, отдельный контейнер образа `kuzatuv-sandbox`) | 10/10 passed; `POST /render` по умолчанию — 10,07 с (G-19 закрыт); 14 проб внутренних адресов и схем (`localhost`, `0.0.0.0`, десятичный/восьмеричный/шестнадцатеричный IP, `[::ffff:127.0.0.1]`, `10.0.0.1`, `ftp:`, `javascript:`, `data:`, логин в URL, `host.docker.internal`, имя контейнера) — 422, краткие формы `127.1`/`0x7f.0.0.1` блокируются на уровне запроса (502 `ERR_BLOCKED_BY_CLIENT`) |
| сети docker | sandbox не резолвит `postgres`, `api`, `worker-collector`; api не резолвит `sandbox`; порт 8100 на хост не опубликован |
| образ с инференсом `kuzatuv-k-ml` (собран из текущего Dockerfile, `WITH_ML=1`, linux/arm64) | `docker run --rm --network none … download_weights --check --skip-ocr` → exit 0; под пользователем `kuzatuv` PDQ (качество 100) и CLIP (512) считаются без сети (G-17 закрыт). **OCR: `ocr()` → `[]`**, в логе «paddleocr: не установлен» (G-21) |
| реальный OCR локально (`KUZATUV_PADDLE_LANG=ru`) | `tests/quality` + `tests/inference/test_ml.py`: 21 passed; `scripts/check_inference.py --require-ocr` → `KAZINO BONUS 200%`. Без переменной: `PaddleOCR не инициализирован: No models are available for lang='cyrillic'` (G-22). Рамки: `BONUS` (9,427,282,512), `200%` (283,430,483,512) при истинной строке (63,392,449,450) (G-23) |
| синтетика | `make_synthetic.py --check` — файлы совпадают с генерацией |
| grep запретов (чужие `models.py`, LLM/AI API, telethon/pyrogram/Instagram, телефоны в открытом виде, заглушки/`NotImplementedError`) | пусто |

### Статус пробелов раунда 1

| № | Статус | Чем проверено |
|---|---|---|
| G-14 | закрыт | `test_all_heads_applied` сравнивает через `get_all_current`; pytest зелёный |
| G-15 | закрыт | `load()` → `enabled=False` + отключение уже существующих; прогон воркера: 0 запросов к каналам из `load()` |
| G-16 | закрыт | `CHANGELOG.md`: записи M1, M2, M7 (inference), M8, M9 (inference), M10, инфраструктура инференса |
| G-17 | закрыт | образ `WITH_ML=1` собран на linux/arm64, веса в `/opt/models`, работает без сети под `kuzatuv` |
| G-18 | закрыт частично | extra `ocr` (paddleocr + paddlepaddle) в `pyproject.toml`/`uv.lock`, ставится в образ; локально OCR работает. В образе на linux/arm64 — нет → G-21 |
| G-19 | закрыт | `DEFAULT_IDLE_SECONDS = MAX_WAIT_SECONDS`; замер 10,07 с; live-тесты 10/10 |
| G-20 | закрыт | `t.me` убран из `IMAGE_HOST_SUFFIXES`; тест `test_image_on_tme_host_not_fetched_bypassing_tme_limiter` |

### Пробелы волны A (раунд 2)

| № | Owner | Severity | ID | Суть |
|---|---|---|---|---|
| G-21 | inference | major | 7.8-17, 7.8-19, 3-17 | `kuzatuv/inference/ocr.py:315-319` (`PaddleOCRBackend.__init__`): в `PaddleOCR(...)` не передаётся `cpu_threads`. PaddleOCR 3.x берёт 10 потоков и в контейнере Docker Desktop (8 ядер, linux/arm64) падает с SIGSEGV; `scripts/check_inference.py --drop-broken-ocr` при сборке удаляет `paddleocr`, и в образе `WITH_ML=1` `ocr()` возвращает `[]` («paddleocr: не установлен»). Исправить: в наборе параметров для 3.x передавать `cpu_threads=max(1, min(os.cpu_count() or 1, 8))` (env `KUZATUV_OCR_THREADS` для переопределения); после правки integration пересобирает образ `WITH_ML=1` — проверка: `docker run --rm --network none <образ> python scripts/check_inference.py --require-ocr` → exit 0, `KAZINO` распознан |
| G-22 | inference | minor | 7.8-19 | `kuzatuv/inference/ocr.py:314`: умолчание `KUZATUV_PADDLE_LANG="cyrillic"` — такого языка нет в `paddleocr` 3.7.0 из `uv.lock` (`No models are available for lang='cyrillic'`), движок молча не загружается; `.venv/bin/pytest -q` без env пропускает 3 OCR-теста. Исправить: умолчание `ru` (или маппинг `cyrillic → ru` для 3.x), таблицу в `kuzatuv/inference/NOTES.md` поправить; в причину отказа (`ocr.py:437`, «ошибка загрузки») добавить текст исключения |
| G-23 | inference | major | 7.8-18, 7.8-01 | `kuzatuv/inference/ocr.py:315-319`: для 3.x не выключены `use_doc_orientation_classify` и `use_doc_unwarping` — включается UVDoc, рамки приходят в координатах «выпрямленной» картинки. На `banner_ocr_kazino.jpg`: `BONUS` = (9,427,282,512), `200%` = (283,430,483,512) при истинной строке (63,392,449,450) — IoU ≈ 0,14, рамка уходит за текст до края картинки; `KAZINO` = (18,167,496,299) вместо (46,198,469,295). Для M9 («слово на баннере подсвечено рамкой») рамка будет не на слове. Исправить: передавать `use_doc_orientation_classify=False, use_doc_unwarping=False`; в `tests/quality/test_ocr_banner.py` добавить проверку IoU ≥ 0.5 для `BONUS`/`200%` (истинная строка ≈ (63,392,449,450)), не только для `KAZINO` |
| G-24 | collector | minor | 9-26 | `kuzatuv/collector/handlers.py:31`: `on_source_discovered` добавляет любой канал с `enabled=True`. В синтетике есть обнаруживаемый канал `@syn_profit_signals` (и упоминания `@syn_…_bot`); как только graph/smart_search начнут публиковать `source.discovered.v1`, настоящий краулер пойдёт на `t.me/s/syn_…` (проверено вручную опубликованным событием: `GET https://t.me/s/syn_profit_signals … 302`). Исправить: username с префиксом `syn_` (зарезервирован синтетикой, раздел 9) добавлять с `enabled=False`; тест в `tests/collector/test_handlers.py` |

### Замечания (не пробелы ворот)

- Основной стек (`kuzatuv-*`) запущен 2 часа назад на старом образе: после исправлений интеграции — `make up` заново (в т.ч. sandbox с умолчанием 10 с).
- Первичный сбор 54 каналов — около 26 минут (картинки с лимитом); в это время APScheduler раз в минуту пишет WARNING «maximum number of running instances reached», hot-интервал 15 мин на первом круге не выдерживается. Логгер `httpx` на INFO печатает URL каждой картинки. При обрыве соединения CDN в лог идёт полный traceback (WARNING) — шумно, секретов нет.
- `7.8-16`: сборка образа с инференсом проверена только на linux/arm64 (машина демо); amd64 не проверялся.
- `has_reklama_mark` срабатывает на подписи «Reklama uchun: @admin» (буква 7.1 п. 4) — вопрос к классификатору/ментору.
- Служебные сообщения канала выглядят как пропуски и помечаются удалёнными (`TODO(вопрос)` в `kuzatuv/collector/NOTES.md`).
- Песочница не проверяет DNS-имена, которые резолвятся в частные адреса (`TODO(вопрос)`); создавать правила может и `inspector` (утверждает только `admin`).
- `kuzatuv/demo.py:4` — `TODO(интеграция):` вместо `TODO(вопрос):`; `mypy`: unused type: ignore в `kuzatuv/demo.py:53` (FIN).
- Порядок раздела 13: M0 закрыт; сделаны M1, M2, M8, M10 и заготовки inference/синтетики для M4/M7/M9; модулей M3–M7, M11 ещё нет — порядок не нарушен.

### Требуют человека

- 7.3-54: сверить на lex.uz 9 цитат ЗРУ-776 (`https://lex.uz/ru/docs/6052633`), заменить 4 пересказа дословным текстом, проставить `verified=true` (`PATCH /v1/legal-texts/{id}`). Инструмент готов.
- 7.8-02 / 3-16: источник ONNX-моделей Xattot (URL и SHA-256 архива с `det.onnx`, `rec.onnx`, `dict.txt`) — публичного пакета нет; build-arg `XATTOT_MODEL_URL`/`XATTOT_MODEL_SHA256` готовы.
- 12-01..12-05: ответы ментора (12-02 — пороги меняются без правки кода).
- 9-22, 11-21: правило показа реальных данных и ручная разметка 100 постов — инструменты на будущих этапах.

### Итог по пунктам

Всего 831 пункт (добавлены 7.8-18, 7.8-19, 9-26): done — 330, partial — 11, missing — 482 (из них 479 — этапы ещё не начаты), needs_human — 8. Пункты волны A: done — все, кроме 7.8-17, 7.8-18, 7.8-19, 3-17 (G-21…G-23), 9-26 (G-24), 7.8-02/3-16 (нужны модели Xattot — человек) и 7.3-54 (needs_human).

---

## История: ворота «Волна A (M1, M2, M10, inference, синтетика, M8)», раунд 1/3 — 3 декабря 2026

**Вердикт: off_track.** Код волны A по существу готов и проверен прогоном (collector на реальном t.me, knowledge через API, песочница с настоящим Chromium, синтетика, inference с реальными PDQ/CLIP), но pytest красный (1 упавший тест, G-14) и найдено 6 пробелов в области этапа: синтетические каналы попадают под настоящий краулер (G-15), образ с инференсом не собирается (G-17), OCR-движка нет ни в одном образе (G-18), нет записей CHANGELOG (G-16), два мелких отступления (G-19, G-20).

### Что запускалось

| Проверка | Итог |
|---|---|
| `.venv/bin/pytest -q` | **1 failed**, 587 passed, 39 skipped. Упал `tests/core/test_migrations.py::test_all_heads_applied` (G-14). Skip: 21 — подписки ещё не созданных модулей, 9 — схемы событий будущих модулей, 9 — `tests/sandbox/test_live.py` без `KUZATUV_SANDBOX_LIVE_URL` (прогнаны отдельно, см. ниже), 1 — реальный OCR (движка нет) |
| `.venv/bin/pytest -q tests/collector tests/knowledge tests/inference tests/synthetic tests/sandbox` | 343 passed, 10 skipped |
| `ruff check .` / `ruff format --check .` | чисто (110 файлов) |
| `make audit` (pip-audit) | уязвимостей нет |
| `mypy kuzatuv` (не блокирует) | 1 ошибка: `kuzatuv/demo.py:53` unused type: ignore |
| стек с нуля из чистой копии (`docker compose -p kuzatuv_audit up -d --build`, `.env` = `.env.example` + порты 5434/8010) | сборка и запуск ок; api/sandbox healthy, migrate Exited(0), воркеры Up; `/health` = 200; `python -m kuzatuv.seed`: 54 канала, 9 цитат, 7 словарей (340 терминов), 9 правил, набор правил v1 |
| knowledge через API (curl) | без токена 401 на всех путях; `/v1/rule-sets/active` = v1, пороги 30/60, 9 правил с весами 40/40/35/20/20/15/15/15/10, словари в снимке; POST/PATCH `status=active` → 422; approve инспектором → 403; approve автором → 403; approve без `legal_text_id` → 422; правка активного правила создаёт черновик v2, после approve админом и publish — новый набор с весом 25, старая версия `retired`; publish инспектором → 403; `rules.published.v1` в outbox в той же транзакции, обработано воркером; поиск по законам: `websearch_to_tsquery` + `<b>…</b>` в `headline`, инъекция в `q` безвредна; цитата без `url` → 422, url не lex.uz → 422; удаление используемых словаря/цитаты → 409 |
| collector на реальном t.me (воркер в стеке аудита, сид 54 канала) | первый тик: 54/54 канала опрошены, 162 страницы (лента + 2 страницы истории `?before=`), 2778 постов у 54 каналов, 2366 с картинками в BlobStore, 53 с пометкой рекламы; дублей `(channel_id, message_id)` — 0; `post.captured.v1` — 2869 событий на 2869 разных постов (включая 91 синтетический), все обработаны, ошибок 0; ответов 429 не было; второй тик (hot-каналы повторно) — 0 новых постов; отдельный повторный опрос 4 каналов — 0 новых, 0 правок; перепроверки: 5 `ok`, 1 `album`; пропуски: 42 заглушки с интервалом и 42 `post.deleted.v1` |
| collector API | POST канала по ссылке `https://t.me/s/Kun_Uz` → существующий (200), неверный username/priority → 422, PATCH по username, 404 на несуществующий; `/v1/posts?channel=&since=` фильтрует; интервал удаления (`deleted_from`/`deleted_to`, `is_stub`) виден в API |
| парсер на фикстуре `tests/collector/fixtures/daryo.html` (реальная страница, 112 КБ) | 20 постов, у всех 20 есть текст, время, просмотры, ссылки и картинки; шапка: название, 537 000 подписчиков |
| перепроверки на реальных данных | embed 12 реальных постов: текст совпадает с сохранённым у всех 12 (ложных `edited` нет), альбом распознан как `album`; проверка пропусков: 2 реальных пропуска → 2 заглушки с интервалом + `post.deleted.v1` |
| песочница с настоящим Chromium (9 сценариев `tests/sandbox/test_live.py`, запущены из контейнера worker-pipeline) | 9/9: JS-редирект `go.fastprofit.example` → `fastprofit.example/start/`, meta refresh, трекеры в HTML, скриншот 1280×800, формы не отправлены, загрузки отменены, всплывающие окна закрыты, `file://` и `http://postgres:5432` → 422, зависшая страница → 504 за 30 с и песочница жива после неё; `127.0.0.1`, `169.254.169.254`, `[::1]`, `worker-pipeline` → 422 |
| сети docker | sandbox не резолвит `postgres`, `api`, `worker-collector`; api не резолвит `sandbox`; порт 8100 на хост не опубликован |
| синтетика | `make_synthetic.py --check` — файлы совпадают с генерацией; `python -m kuzatuv.demo` дважды: 20 каналов, 91 пост через `collector.service.ingest_page_html`, 91 `post.captured.v1`, повтор — 0 новых |
| синтетика + настоящий краулер | после `python -m kuzatuv.demo` воркер в следующем же тике запросил настоящий Telegram: `GET https://t.me/s/syn_toshkent_yangiliklari … 302` и так по всем 20 каналам `syn_…`; `find_gaps` выдаёт 75 пропусков в синтетических каналах, embed `t.me/syn_kino_tv/3910?embed=1` разбирается как `not_found` — проверки пропусков превратят их в заглушки с `post.deleted.v1` (G-15) |
| образ с инференсом: `docker build --build-arg WITH_ML=1 .` (Docker linux/arm64) | **не собирается**: `Failed to build pdqhash==0.2.9 … error: [Errno 2] No such file or directory: 'g++'` (G-17) |
| grep запретов (импорт чужих `models.py`, LLM/AI API, telethon/pyrogram, прямой импорт pdqhash/open_clip вне inference, заглушки/`NotImplementedError`) | пусто |
| пробелы M0 раунда 3 (G-11, G-12, G-13) | закрыты: «к.м.н.» → `k m n`, «Доставка✅Гарантия» → `dostavka garantiya`, «Казино🔥Бонус» находит «казино», «мўъжиза» → `mo'jiza`; `к.а.з.и.н.о`, `каз💰ино`, `k@zino` по-прежнему → `kazino` + obfuscated |

### Пробелы волны A (раунд 1)

| № | Owner | Severity | ID | Суть |
|---|---|---|---|---|
| G-14 | core | blocker | 0-11, 13-03 | `tests/core/test_migrations.py:47` (`test_all_heads_applied`) падает: `assert applied == set(script.get_heads())`, в `alembic_version` лежат `collector_0001`, `knowledge_0001`, а `get_heads()` возвращает ещё `core_0001`. Миграции применены верно: ревизии модулей объявлены с `depends_on="core_0001"` (CONVENTIONS §7), и Alembic не хранит поглощённую зависимость. Исправить тест: `assert {r.revision for r in script.get_all_current(tuple(applied))} >= set(script.get_heads())` (проверено: для `("collector_0001","knowledge_0001")` — True, для одной ветки — False) |
| G-15 | synthetic_sandbox | major | 9-25 | `data/synthetic/make_synthetic.py:1566-1573` (`load`): каналы `syn_…` добавляются `add_channel(session, username, "seed", "hot", …)` с `enabled=True`. Работающий рядом worker-collector берёт их в опрос (`t.me/s/syn_…` на настоящем Telegram), в проверку пропусков (в синтетике 75 пропусков в номерах) и в перепроверки (41 пост после 2026-12-04 06:00 UTC). Настоящий t.me отвечает «Post not found» → заглушки `is_stub` и события `post.deleted.v1` в синтетических каналах, позже — пометка самих синтетических постов удалёнными. Исправить: в `load()` передавать `enabled=False` и для уже существующих каналов `syn_…` выставлять `enabled=False` через `collector.service.update_channel`; тест в `tests/synthetic/test_load.py`: после `load()` `channels_due`, `find_gaps`, `posts_due_for_recheck` не содержат `syn_…` |
| G-16 | integration | minor | 13-20, 13-21, 13-27, 13-29, 0-13 | В `CHANGELOG.md` только запись M0. Фрагменты `changelog.d/collector.md` (M1, M10), `knowledge.md` (M2), `synthetic_sandbox.md` (M8, синтетика), `inference.md` не сведены. Добавить записи M1, M2, M8, M10 (и inference/синтетика) |
| G-17 | integration | major | 7.8-12, 7.8-16 | `Dockerfile:19-21`: при `WITH_ML=1` `uv sync --extra ml` падает на linux/arm64 — у `pdqhash==0.2.9` нет колеса, а в `python:3.12-slim` нет `g++`. Образ с PDQ/CLIP получить нельзя, требование «веса скачиваются один раз при сборке образа» не выполняется. Кроме того (по коду, до этого шага сборка не доходит): `python -m kuzatuv.inference.warmup` выполняется от root без `HF_HOME` (веса уйдут в `/root/.cache`), а процесс работает под `kuzatuv` — веса ему не видны. Исправить: поставить `g++`/`build-essential` на время установки зависимостей при `WITH_ML=1`; `ENV HF_HOME=/opt/models/hf XATTOT_MODEL_DIR=/opt/models/xattot` до шага загрузки, после него `chmod -R a+rX /opt/models` и `ENV HF_HUB_OFFLINE=1` (как просит `kuzatuv/inference/NOTES.md`). Проверка: `docker build --build-arg WITH_ML=1 -t k-ml . && docker run --rm --network none k-ml python -m kuzatuv.inference.download_weights --check --skip-ocr` → exit 0. Решить и записать в README, каким образом идёт демо: по умолчанию `WITH_ML=0`, и стек из `make up` остаётся без PDQ/CLIP |
| G-18 | integration | major | 3-17, 7.8-03, 7.8-17 | Запасной OCR-движок раздела 3 (PaddleOCR) не входит ни в `pyproject.toml` (extra `ml`: torch, torchvision, open_clip_torch, onnxruntime, pdqhash), ни в `Dockerfile`; моделей Xattot нет (`XATTOT_MODEL_URL` не задан). В любом образе `inference.service.ocr()` возвращает `[]`: `pytest` — `SKIPPED tests/inference/test_ml.py:215: OCR-движок не установлен: xattot: нет моделей в /opt/models/xattot; paddleocr: не установлен`. Адаптеры проверены только на подменённых движках. Исправить: добавить запасной движок в образ с инференсом (extra, например `ocr`: `paddleocr` + `paddlepaddle`, модели скачиваются при сборке шагом `download_weights`) либо положить ONNX-модели в формате адаптера Xattot (`det.onnx`, `rec.onnx`, `dict.txt`) через `XATTOT_MODEL_URL`/`XATTOT_MODEL_SHA256` как build-arg; тест `tests/inference/test_ml.py` (реальный OCR на `banner_ocr_kazino.jpg`) должен проходить без skip |
| G-19 | synthetic_sandbox | minor | 7.5-20 | `sandbox/sandbox_service/renderer.py:29` `DEFAULT_IDLE_SECONDS = 3.0`: по умолчанию песочница заканчивает через 3 с без переходов (замер: `POST /render {"url":"https://slimfit.example/"}` — 3,1 с), а ТЗ 7.5 требует «открыть, ждать 10 с». Редирект, отложенный более чем на 3 с после загрузки, не будет пойман. Исправить: умолчание `idle_seconds` = 10 (ранний выход — только если клиент явно передал меньшее значение); поправить `sandbox/README.md`, тесты и `test_live.py` (`elapsed_ms`) |
| G-20 | collector | minor | 7.1-34 | `kuzatuv/collector/client.py:42` `IMAGE_HOST_SUFFIXES` содержит `"t.me"`: картинка с хоста `t.me` качается через `fetch_image` (строки 250-272) — мимо общего лимита `TME_MAX_RPM`, случайной задержки и пауз на 429. Убрать `t.me` из списка CDN (или вести такие запросы через `_get_tme`); тест: URL картинки на `t.me` не скачивается в обход лимитера |

### Замечания (не пробелы ворот)

- Основной стек (`docker compose ps`, проект `kuzatuv`) не пересобран после волны A: в его БД только `core_0001`, в `/openapi.json` один путь, worker-collector крутит пустые тики. Интеграции — `make up` заново.
- Первичный сбор 54 каналов занимает около 25–30 минут (3 страницы на канал, картинки с лимитом 120/мин), пока тик идёт, APScheduler раз в минуту пишет WARNING «maximum number of running instances reached». Логгер `httpx` на уровне INFO печатает URL каждой картинки — шумно, секретов нет.
- `has_reklama_mark` срабатывает на подписи «Reklama uchun: @admin» (буква ТЗ 7.1 п. 4: слово `reklama` в тексте) — такие каналы никогда не получат `no_reklama_mark`. Вопрос к ментору/классификатору, не пробел collector.
- Служебные сообщения канала (закреп, смена фото) выглядят как пропуски и помечаются удалёнными (`TODO(вопрос)` в `kuzatuv/collector/NOTES.md`).
- Песочница не проверяет DNS-имена, которые резолвятся в частные адреса (`TODO(вопрос)` в заметках); для graph остаётся пункт 10-20.
- `kuzatuv/demo.py:4` — `TODO(интеграция):` вместо формата `TODO(вопрос):` (0-14, FIN). `make demo` идёт в контейнере `api`, который не видит песочницу (заметка synthetic_sandbox для интеграции, этап M5/M8).
- Юридические цитаты: 9 записей, все `verified=false`; 4 из них (`zru776_st16_ch3`, `zru776_st43`, `zru776_st46`, `zru776_st47`) — пересказ, близкий к тексту, а не дословная цитата (признано в `kuzatuv/knowledge/NOTES.md`).
- Порядок раздела 13: M0 закрыт, сделаны M1, M2, M8 (песочница), M10 и заготовки inference/синтетики для M4/M7/M9; модулей M3–M7, M11 ещё нет — порядок не нарушен.

### Требуют человека

- 7.3-54: сверить на lex.uz тексты, части и дату редакции 9 цитат ЗРУ-776 (`https://lex.uz/ru/docs/6052633`), заменить 4 пересказа дословным текстом, проставить `verified=true` (`PATCH /v1/legal-texts/{id}`). Инструмент готов.
- 7.8-02: откуда брать ONNX-модели Xattot (URL и SHA-256 архива с `det.onnx`, `rec.onnx`, `dict.txt`) — публичного пакета нет.
- 12-01..12-05: ответы ментора. 12-02 — пороги меняются без правки кода (`POST /v1/rule-sets/publish` с `thresholds`, env `SCORE_YELLOW`/`SCORE_RED`).
- 9-22, 11-21: правило показа реальных данных и ручная разметка 100 постов — инструменты на будущих этапах.

### Итог по пунктам

См. таблицу статусов ниже (обновлена на этот раунд). Пункты волны A: done — все, кроме перечисленных в пробелах (7.1-34, 7.5-20, 7.8-02, 7.8-03, 7.8-12, 7.8-16, 7.8-17, 9-25, 3-16, 3-17, 13-20, 13-21, 13-27, 13-29) и 7.3-54 (needs_human).

---

## История: ворота M0, раунд 3/3 — 3 декабря 2026

**Вердикт: off_track** (G-09 и G-10 закрыты и перепроверены прогоном; инфраструктура, outbox, безопасность, blob, Alembic, CONVENTIONS — без замечаний; тесты зелёные. Остаются 3 minor-пробела в `kuzatuv/core/text.py` (6.2): ложные `obfuscated` и потеря границ слов на обычном рекламном тексте).

### Что запускалось

| Проверка | Итог |
|---|---|
| `.venv/bin/pytest -q` | 192 passed, 34 skipped (21 — подписки ещё не созданных модулей, 13 — схемы событий ещё не опубликованы модулями), 0 failed |
| `.venv/bin/ruff check .` / `ruff format --check .` | чисто (43 файла) |
| `make test` (ruff + pip-audit + pytest) | exit 0; pip-audit: уязвимостей нет |
| `.venv/bin/mypy kuzatuv` (не блокирует) | 1 ошибка: `kuzatuv/demo.py:53` unused type: ignore |
| основной стек (`docker compose ps`) | api/sandbox healthy, migrate Exited(0), оба воркера Up; `/health` = 200 |
| стек с нуля из «чистого клона» (копия только файлов, которые попадут в git; `data/synthetic` отсутствует; `.env` = `.env.example`; проект `kuzatuv_audit`) | сборка проходит (G-10 закрыт); все сервисы Up/healthy; `/health`, `/docs`, `/openapi.json` = 200; 9 схем, `core.outbox`/`core.inbox` по 6.1, vector 0.8.6; строка в outbox обработана воркером за <4 c; `seed`/`demo` exit 0; `docker compose stop` → оба воркера Exited (0); pytest в копии: 192 passed |
| сети docker | sandbox не резолвит `postgres` и `api`; api не резолвит `sandbox`; pipeline → `sandbox:8100/health` ок |
| CONVENTIONS §7 | устаревшая оговорка убрана, описано фактическое поведение фильтра (G-09 закрыт) |
| grep запретов (LLM/AI API, telethon/pyrogram, Instagram, Keycloak, RabbitMQ, импорт чужих `models.py`) | пусто |
| пробы `normalize` (~130 строк: рекламные фразы, сокращения, эмодзи, «+», узбекская кириллица) | найдены G-11, G-12, G-13 |

### Статус пробелов раунда 2

| № | Статус | Чем проверено |
|---|---|---|
| G-09 | закрыт | `docs/CONVENTIONS.md` §7: абзац заменён описанием `include_name` + `include_object` |
| G-10 | закрыт | сборка образа из копии без `data/synthetic` и запуск стека с нуля; `data/seeds/.gitkeep`; `tests/integration/test_dockerfile.py` |

### Пробелы M0 (раунд 3)

| № | Owner | Severity | ID | Суть |
|---|---|---|---|---|
| G-11 | core | minor | 6.2-22 | `kuzatuv/core/text.py:303-306` (`_deobfuscate_core`): токен из ≥3 сегментов по ≤2 буквы через точку склеивается и ставит `obfuscated=True`. Обычные сокращения дают ложный признак: «к.м.н.»→`kmn`, «Ф.И.О.»→`fio`, «U.S.A.»→`usa`, «и.т.д.»→`itd`, «t.f.n.»→`tfn`, «С.Н.Г.», «к.п.д.», «ул.д.кв»→`uldkv`. Противоречит CONVENTIONS §11 («только если ≥4 однобуквенных сегмента») и правилу для разрядки пробелами (`_is_spelled_word`: ≥4 буквы). Ожидается: внутри токена те же условия, что и для разрядки (≥4 сегмента, единый регистр слова), иначе сегменты остаются отдельными словами и `obfuscated=False`; `к.а.з.и.н.о`, `ka.zi.no` (если оставляете слоги — тоже ≥4 букв суммарно и не сокращение) по-прежнему → `kazino`. Добавить эти строки в `test_no_false_obfuscation` |
| G-12 | core | minor | 6.2-17, 6.2-22 | `kuzatuv/core/text.py:333`: любой символ категорий So/Sk/Sm между буквами удаляется как «шум», поэтому два полных слова, разделённые эмодзи, «+», «→», «~», «\|» без пробелов, склеиваются в одно и ставят `obfuscated=True`: «Доставка✅Гарантия»→`dostavkagarantiya`, «Сифат✅Кафолат✅Арзон нарх»→`sifatkafolatarzon narx`, «Internet+TV»→`internettv`, «Кофе+десерт», «Обучение+трудоустройство», «Казино🔥Бонус»→`kazinobonus`. Следствия: ложный +15 `obfuscation` на типичной легальной рекламе Telegram и пропуск словарных терминов (`contains_term(normalize("Казино🔥Бонус"), "казино")` = False). Ожидается: такие символы между двумя полноценными словами — разделитель (пробел), `obfuscated=False`; склейка только когда это действительно разрыв одного слова (`каз💰ино`, `ка*зи*но`, `ка+зи+но` → `kazino`, obfuscated=True) — например, если хотя бы один из кусков короткий (≤3 букв) и следующий кусок не начинается с заглавной после строчной. Тесты на оба случая |
| G-13 | core | minor | 6.2-02, 6.2-12 | `kuzatuv/core/text.py` (`transliterate` + `_final_words`, строки 414-453): сочетание «ўъ» даёт `o'` + `'`, второй апостроф превращается в пробел и слово рвётся: `normalize("мўъжиза").clean == "mo' jiza"`, «мўътабар»→`mo' tabar`, «мўъжизавий дори»→`mo' jizaviy dori`. Кириллическая и латинская записи одного слова не совпадают (`normalize("mo'jiza").clean == "mo'jiza"`), словарный термин латиницей не найдёт кириллический текст. Ожидается `mo'jiza`, `mo'tabar`, `mo'tadil` (ъ после ў/ғ не даёт второго апострофа). Добавить тест |

### Замечания (не пробелы M0)

- `data/synthetic/` пуст и без `.gitkeep` — в клон не попадёт (сборке не мешает: Dockerfile создаёт каталог). Владелец — synthetic_sandbox, наполнится на M4.
- `kuzatuv/integration/NOTES.md:7` всё ещё пишет, что worker-collector перезапускается — устарело.
- `mypy kuzatuv`: `kuzatuv/demo.py:53` unused `type: ignore` (3-28, FIN). `kuzatuv/demo.py:4`: `TODO(интеграция):` вместо формата ТЗ `TODO(вопрос):` (0-14, FIN).
- `normalize("H1N1")`→`hin1`, `S0S`→`sos` с `obfuscated=True` — редкие случаи leet-правила, по букве ТЗ допустимо.
- Порядок раздела 13 соблюдён: сделан только M0 (+ точка входа worker-collector без логики M1), модулей M1+ нет.

### Требуют человека (инструменты — на будущих этапах)

7.3-54 (сверка текстов с lex.uz), 9-22, 11-21 (разметка 100 реальных постов), 12-01..12-05 (ответы ментора), 13-06 (50 реальных каналов, нужен доступ к t.me).

### Итог по пунктам M0

118 пунктов этапа M0: done — 107, partial — 11 (0-02, 2-15, 4-16, 4-25, 4-26, 6.1-22 — доделываются владельцами модулей на их этапах, не пробел M0; 6.2-02, 6.2-12, 6.2-17, 6.2-22 — G-11..G-13; 13-01 — из-за G-11..G-13).

---

## История: ворота M0, раунд 2/3 — 3 декабря 2026

**Вердикт: off_track** (все 8 пробелов раунда 1 закрыты и перепроверены прогоном; найдено 2 новых minor-пробела в области M0; тесты зелёные).

### Что запускалось

| Проверка | Итог |
|---|---|
| `.venv/bin/pytest -q` | 186 passed, 21 skipped (подписки ещё не созданных модулей), 0 failed |
| `.venv/bin/ruff check .` / `ruff format --check .` | чисто (42 файла) |
| `make test` (ruff + pip-audit + pytest) | exit 0; pip-audit: уязвимостей нет |
| `.venv/bin/mypy kuzatuv` (по возможности, не блокирует) | 1 ошибка: `kuzatuv/demo.py:53` unused type: ignore |
| `make up` | exit 0, `/health` = 200 `{"status":"ok","db":"ok"}`; api/sandbox healthy, migrate Exited(0), worker-collector и worker-pipeline Up |
| `make migrate`, `make seed`, `make demo` | exit 0 (сидов/синтетики/дел ещё нет — шаги честно пропускаются) |
| стек с нуля (`docker compose -p kuzatuv_audit --env-file .env.example up -d --build`, чистые тома) | все сервисы Up/healthy; `/docs`, `/openapi.json` = 200; 9 схем, `core.outbox`/`core.inbox` по 6.1, vector 0.8.6; строка в outbox обработана воркером; SIGTERM → оба воркера Exited (0) |
| сети docker | sandbox не резолвит `postgres` и `api`; api и worker-collector не видят sandbox; pipeline → `sandbox:8100/health` ок |
| сценарий CONVENTIONS §7 на копии репозитория (пробный модуль collector, отдельная БД) | работает: первая ревизия содержит только `collector.channels`, `upgrade heads` ок, вторая ревизия — только `collector.posts`, третья — пустая, `downgrade base` ок |
| `docker compose config` с пробным `.env` (LOG_LEVEL, OUTBOX_BATCH_SIZE, CORS_ORIGINS, DB_POOL_SIZE, KUZATUV_DISCOVERY_STRICT) | значения доходят до api/воркеров |
| пробы `setup_logging` + `log.exception` с телефоном/Bearer/секретами в тексте исключения | в выводе только маски (`+998 90 ***-**-67`, `Bearer ***`) |
| пробы `normalize` (40+ строк: сокращения, разрядка, гомоглифы, ссылки, апострофы) | соответствуют 6.2 |
| сборка образа без каталога `data/` (как после `git clone`) | **падает**: `"/data": not found` (G-10) |

### Статус пробелов раунда 1

| № | Статус | Чем проверено |
|---|---|---|
| G-01 | закрыт | CLI-сценарий на копии репозитория + `tests/integration/test_alembic_autogenerate.py` |
| G-02 | закрыт | команды из CONVENTIONS §7 выполнены дословно |
| G-03 | закрыт | `docker compose ps`: worker-collector Up; `tests/collector/test_worker.py` (10 тестов) |
| G-04 | закрыт | проба + `test_logged_exception_traceback_is_redacted` |
| G-05 | закрыт | `test_last_error_has_no_phones_or_tokens`, `test_crash_last_error_is_redacted` |
| G-06 | закрыт | проба + `test_abbreviations_not_glued` |
| G-07 | закрыт | `docker compose config` + `tests/integration/test_compose_env.py` |
| G-08 | закрыт | CONVENTIONS §4.3 — таблица обязательных полей `data` 13 событий |

### Пробелы M0 (раунд 2)

| № | Owner | Severity | ID | Суть |
|---|---|---|---|---|
| G-09 | core | minor | 13-01 (CONVENTIONS) | `docs/CONVENTIONS.md` §7, строки 267–271: абзац «Пока фильтр в `migrations/env.py` не исправлен интеграцией, не полагайся на него… вручную удали все операции над чужими схемами» устарел и противоречит коду — фильтр (`include_object` + `include_name`) работает. Убрать оговорку, описать фактическое поведение. Интеграция просила об этом в `kuzatuv/integration/NOTES.md` («Нужно от других») |
| G-10 | integration | minor | 13-01, 0-12 (раздел 4: `data/`) | `data/seeds/` и `data/synthetic/` пусты и без `.gitkeep` (`git add -n data` → 0 файлов), а `Dockerfile:27` делает `COPY data ./data` — после `git clone` сборка образа падает `"/data": not found`, `make up` с нуля не поднимется. В `migrations/<module>/` `.gitkeep` есть, в `data/` — нет |

### Замечания (не пробелы M0)

- `mypy kuzatuv`: `kuzatuv/demo.py:53` unused `type: ignore` (3-28, FIN, «по возможности»).
- `kuzatuv/demo.py:4`: `TODO(интеграция):` — формат ТЗ `TODO(вопрос):` (0-14, FIN).
- `kuzatuv/integration/NOTES.md` всё ещё пишет, что worker-collector перезапускается — устарело.
- `Dockerfile` не копирует `frontend/` — понадобится на M6. `sandbox/` — заглушка `/health` до M8.
- Порядок раздела 13 соблюдён: сделан только M0 (+ точка входа worker-collector без логики M1), модулей M1+ нет.
- Запрещённое (LLM/AI API, telethon/pyrogram, Instagram, Keycloak, RabbitMQ), импорт чужих `models.py` — не найдено.

### Требуют человека (инструменты — на будущих этапах)

7.3-54 (сверка текстов с lex.uz), 9-22, 11-21 (разметка 100 реальных постов), 12-01..12-05 (ответы ментора), 13-06 (50 реальных каналов, нужен доступ к t.me).

### Итог по пунктам M0

118 пунктов этапа M0: done — 111, partial — 7 (0-02, 2-15, 4-16, 4-25, 4-26, 6.1-22 — доделываются владельцами модулей на их этапах, не пробел M0; 13-01 — из-за G-09, G-10).

---

## История: ворота M0, раунд 1/3 — 3 декабря 2026

**Вердикт: off_track** (в области M0 есть пробелы; тесты зелёные).

### Что запускалось

| Проверка | Итог |
|---|---|
| `.venv/bin/pytest -q` | 145 passed, 21 skipped (пропуски — подписки ещё не созданных модулей), 0 failed |
| `.venv/bin/ruff check .` / `ruff format --check .` | чисто |
| `make test` (ruff + pip-audit + pytest) | зелёный; pip-audit: уязвимостей нет |
| `.venv/bin/mypy kuzatuv` (по возможности) | 1 ошибка: `kuzatuv/demo.py:53` unused type: ignore |
| `make up` | exit 0, `/health` = 200 `{"status":"ok","db":"ok"}`, `/docs` = 200; **worker-collector — Restarting (1)** |
| стек с нуля (`docker compose -p kuzatuv_audit --env-file .env.example up -d --build`, чистые тома) | postgres/api/sandbox healthy, migrate Exited(0), worker-pipeline Up, **worker-collector Restarting (1)** |
| схема БД после миграции | 9 схем (core + 8 модулей), `core.outbox`, `core.inbox`, расширение vector, колонки по 6.1 |
| сети docker | sandbox не резолвит `postgres`; api не видит sandbox; pipeline видит sandbox |
| сценарий CONVENTIONS §7 «первая ревизия модуля» (копия репозитория, пробный модуль) | **не работает** (G-01, G-02) |
| ручные пробы normalize / mask_phone / hash_phone / BlobStore (path traversal, read-only) | совпадают с ТЗ, кроме G-06 |

### Пробелы M0

| № | Owner | Severity | ID | Суть |
|---|---|---|---|---|
| G-01 | integration | major | 3-07, 4-25 | `migrations/env.py`: `-x module=<m>` не фильтрует таблицы metadata — autogenerate ревизии collector содержит `create_table` для `core.inbox`/`core.outbox`; `alembic upgrade heads` падает `relation "inbox" already exists` |
| G-02 | core | major | 3-07 | `docs/CONVENTIONS.md` §7 (строки 217, 228): `alembic revision --autogenerate -x module=collector` → `alembic: error: unrecognized arguments: -x module=collector`; `-x` должен стоять до подкоманды |
| G-03 | collector | minor | 13-02, 5-03 | `make up`: сервис `worker-collector` в цикле перезапуска — `No module named kuzatuv.workers.collector` |
| G-04 | core | major | 10-15, 10-16 | `RedactingFilter` не маскирует traceback (`log.exception`): телефон и Bearer-токен из текста исключения попадают в лог открыто |
| G-05 | core | minor | 2-10, 6.1-09 | `core.outbox.last_error` получает `repr(exc)` без маскирования (events.py:323, 353) — телефон может оказаться в БД в открытом виде вне сырого текста поста |
| G-06 | core | minor | 6.2-22 | `normalize("и т. д. и т. п.")` → `clean='itditp'`, `obfuscated=True`; так же «т.е. и т.д.», «и в т. ч.» — ложный признак obfuscation (+15) на обычном русском тексте |
| G-07 | integration | minor | 5-20 | `docker-compose.yml` передаёт в контейнеры только 11 переменных; `LOG_LEVEL`, `CORS_ORIGINS`, `OUTBOX_*`, `KUZATUV_*`, `DB_*` из `.env` (описаны в `.env.example`) до приложения не доходят |
| G-08 | core | minor | 6.1-21, раздел 8 | в `docs/CONVENTIONS.md` нет согласованных полей `data` для 13 событий — публикаторы и слушатели, работающие параллельно, не имеют общего контракта |

### Замечания (не пробелы M0)

- `Dockerfile` не копирует `frontend/` — понадобится на M6 (записано в `kuzatuv/integration/NOTES.md`).
- `sandbox/` — временная заглушка `/health`; полная песочница — M8.
- Порядок раздела 13 соблюдён: сделан только M0, модулей M1+ в `kuzatuv/` нет.
- Запрещённое (LLM/AI API, telethon/pyrogram, Instagram, Keycloak, RabbitMQ) в коде и зависимостях не найдено.

### Требуют человека (инструменты — на будущих этапах)

7.3-54 (сверка текстов с lex.uz), 9-22, 11-21 (разметка 100 реальных постов), 12-01..12-05 (ответы ментора), 13-06 (50 реальных каналов, нужен доступ к t.me).

### Статус пунктов чек-листа (актуально на раунд 1 ворот волны B)

Обозначения: done / partial / missing / needs_human. Для этапов после M0 `missing` = этап ещё не начат (это не пробел текущих ворот).

| ID | Этап | Owner | Статус | Примечание |
|---|---|---|---|---|
| 0-01 | FIN | integration | missing | этап не начат |
| 0-02 | M0 | integration | partial | папок модулей ещё нет — их создают владельцы на своих этапах (не пробел M0) |
| 0-03 | FIN | integration | missing | этап не начат |
| 0-04 | FIN | integration | missing | этап не начат |
| 0-05 | FIN | integration | missing | этап не начат |
| 0-06 | FIN | integration | missing | этап не начат |
| 0-07 | FIN | collector | done |  |
| 0-08 | FIN | graph | missing | этап не начат |
| 0-09 | M6 | frontend | missing | этап не начат |
| 0-10 | M1 | collector | done |  |
| 0-11 | FIN | integration | done | волна B, раунд 1: pytest 961 passed, 20 skipped; ruff и pip-audit чисто |
| 0-12 | FIN | integration | missing | этап не начат |
| 0-13 | FIN | integration | missing | этап не начат |
| 0-14 | FIN | integration | missing | этап не начат |
| 1-01 | M6 | frontend | missing | этап не начат |
| 1-02 | M7 | frontend | missing | этап не начат |
| 1-03 | M6 | frontend | missing | этап не начат |
| 1-04 | M6 | frontend | missing | этап не начат |
| 1-05 | M6 | frontend | missing | этап не начат |
| 1-06 | FIN | integration | missing | этап не начат |
| 1-07 | M1 | collector | done |  |
| 1-08 | FIN | integration | missing | этап не начат |
| 1-09 | M0 | core | done |  |
| 1-10 | M0 | core | done |  |
| 1-11 | M0 | core | done |  |
| 1-12 | FIN | integration | missing | этап не начат |
| 1-13 | FIN | integration | missing | этап не начат |
| 1-14 | FIN | integration | missing | этап не начат |
| 1-15 | FIN | integration | missing | этап не начат |
| 1-16 | FIN | integration | missing | этап не начат |
| 2-01 | M3 | classificator | done |  |
| 2-02 | M5 | cases | missing | этап не начат |
| 2-03 | M3 | classificator | done |  |
| 2-04 | M3 | classificator | done |  |
| 2-05 | M3 | classificator | done |  |
| 2-06 | M3 | classificator | done |  |
| 2-07 | M1 | collector | done |  |
| 2-08 | M4 | graph | done |  |
| 2-09 | M4 | graph | done |  |
| 2-10 | M4 | graph | done |  |
| 2-11 | M1 | collector | done |  |
| 2-12 | M1 | collector | done |  |
| 2-13 | FIN | integration | missing | этап не начат |
| 2-14 | M1 | collector | done |  |
| 2-15 | M0 | core | partial | core.inbox и тест идемпотентности готовы; обработчики модулей — на их этапах |
| 3-01 | M0 | integration | done |  |
| 3-02 | M0 | integration | done |  |
| 3-03 | M0 | integration | done |  |
| 3-04 | M0 | integration | done |  |
| 3-05 | M0 | integration | done |  |
| 3-06 | M0 | core | done |  |
| 3-07 | M0 | integration | done | раунд 2: сценарий CONVENTIONS §7 прогнан на копии репозитория (autogenerate -x module=collector → только схема collector; upgrade heads, вторая ревизия, пустой diff, downgrade base — ок) |
| 3-08 | M1 | collector | done |  |
| 3-09 | M1 | collector | done |  |
| 3-10 | M1 | collector | done |  |
| 3-11 | M8 | synthetic_sandbox | done |  |
| 3-12 | M7 | inference | done |  |
| 3-13 | M7 | inference | done |  |
| 3-14 | M7 | inference | done |  |
| 3-15 | M9 | inference | done |  |
| 3-16 | M9 | inference | partial | см. 7.8-02 |
| 3-17 | M9 | inference | done | раунд 3: в образе WITH_ML=1 (linux/arm64, без сети) `ocr()` на баннере → KAZINO, BONUS, 200% |
| 3-18 | M3 | classificator | done |  |
| 3-19 | M7 | inference | done |  |
| 3-20 | M4 | graph | done |  |
| 3-21 | M12 | classificator | done |  |
| 3-22 | M11 | integrator | missing | этап не начат |
| 3-23 | M5 | cases | missing | этап не начат |
| 3-24 | M0 | integration | done |  |
| 3-25 | M0 | integration | done |  |
| 3-26 | M1 | collector | done |  |
| 3-27 | M0 | integration | done |  |
| 3-28 | FIN | integration | missing | этап не начат |
| 3-29 | M0 | integration | done |  |
| 3-30 | M6 | frontend | missing | этап не начат |
| 3-31 | M0 | core | done |  |
| 4-01 | M0 | core | done |  |
| 4-02 | M0 | core | done |  |
| 4-03 | M0 | core | done |  |
| 4-04 | M0 | core | done |  |
| 4-05 | M0 | core | done |  |
| 4-06 | M0 | core | done |  |
| 4-07 | M0 | core | done |  |
| 4-08 | M1 | collector | done |  |
| 4-09 | M7 | smart_search | done |  |
| 4-10 | M2 | knowledge | done |  |
| 4-11 | M3 | classificator | done |  |
| 4-12 | M4 | graph | done |  |
| 4-13 | M5 | cases | missing | этап не начат |
| 4-14 | M11 | integrator | missing | этап не начат |
| 4-15 | M7 | inference | done |  |
| 4-16 | M0 | integration | partial | приложение собирается, автоподключение роутеров проверено тестом; роутеров модулей ещё нет |
| 4-17 | M1 | collector | done |  |
| 4-18 | M0 | integration | done |  |
| 4-19 | FIN | integration | missing | этап не начат |
| 4-20 | M1 | collector | done |  |
| 4-21 | M2 | knowledge | done |  |
| 4-22 | M4 | graph | done |  |
| 4-23 | M4 | synthetic_sandbox | done |  |
| 4-24 | M6 | frontend | missing | этап не начат |
| 4-25 | M0 | integration | partial | есть только migrations/core; ветки модулей — на их этапах (не пробел M0); G-01/G-02 закрыты |
| 4-26 | M0 | integration | partial | tests/core, tests/integration; тесты модулей — на их этапах |
| 4-27 | M0 | integration | done |  |
| 5-01 | M0 | integration | done |  |
| 5-02 | M0 | integration | done |  |
| 5-03 | M1 | integration | missing | этап не начат |
| 5-04 | M0 | integration | done |  |
| 5-05 | M8 | integration | done |  |
| 5-06 | M8 | graph | missing | этап не начат |
| 5-07 | FIN | integration | missing | этап не начат |
| 5-08 | M8 | integration | done |  |
| 5-09 | M0 | integration | done |  |
| 5-10 | M0 | integration | done |  |
| 5-11 | M0 | integration | done |  |
| 5-12 | M0 | integration | done |  |
| 5-13 | M0 | integration | done |  |
| 5-14 | M1 | integration | missing | этап не начат |
| 5-15 | M1 | integration | missing | этап не начат |
| 5-16 | M1 | integration | missing | этап не начат |
| 5-17 | M8 | integration | missing | этап не начат |
| 5-18 | M3 | integration | done |  |
| 5-19 | M3 | integration | done |  |
| 5-20 | M0 | core | done | раунд 2: env_file .env + сквозные необязательные переменные; проверено `docker compose config` |
| 5-21 | M0 | integration | done |  |
| 5-22 | M0 | integration | done |  |
| 5-23 | M0 | integration | done |  |
| 5-24 | M2 | integration | missing | этап не начат |
| 5-25 | M0 | integration | done |  |
| 5-26 | M5 | integration | missing | этап не начат |
| 6.1-01 | M0 | core | done |  |
| 6.1-02 | M0 | core | done |  |
| 6.1-03 | M0 | core | done |  |
| 6.1-04 | M0 | core | done |  |
| 6.1-05 | M0 | core | done |  |
| 6.1-06 | M0 | core | done |  |
| 6.1-07 | M0 | core | done |  |
| 6.1-08 | M0 | core | done |  |
| 6.1-09 | M0 | core | done |  |
| 6.1-10 | M0 | core | done |  |
| 6.1-11 | M0 | core | done |  |
| 6.1-12 | FIN | integration | missing | этап не начат |
| 6.1-13 | M0 | core | done |  |
| 6.1-14 | M0 | core | done |  |
| 6.1-15 | M0 | core | done |  |
| 6.1-16 | M0 | core | done |  |
| 6.1-17 | M0 | core | done |  |
| 6.1-18 | M0 | core | done |  |
| 6.1-19 | M0 | core | done |  |
| 6.1-20 | M0 | core | done |  |
| 6.1-21 | M0 | integration | done |  |
| 6.1-22 | M0 | integration | partial | реестр и автообнаружение готовы; пары раздела 8 пропускаются тестом, пока модулей нет (21 skip) |
| 6.1-23 | M0 | core | done |  |
| 6.1-24 | FIN | integration | missing | этап не начат |
| 6.2-01 | M0 | core | done |  |
| 6.2-02 | M0 | core | done |  |
| 6.2-03 | M0 | core | done |  |
| 6.2-04 | M0 | core | done |  |
| 6.2-05 | M0 | core | done |  |
| 6.2-06 | M0 | core | done |  |
| 6.2-07 | M0 | core | done |  |
| 6.2-08 | M0 | core | done |  |
| 6.2-09 | M0 | core | done |  |
| 6.2-10 | M0 | core | done |  |
| 6.2-11 | M0 | core | done |  |
| 6.2-12 | M0 | core | done |  |
| 6.2-13 | M0 | core | done |  |
| 6.2-14 | M0 | core | done |  |
| 6.2-15 | M0 | core | done |  |
| 6.2-16 | M0 | core | done |  |
| 6.2-17 | M0 | core | done |  |
| 6.2-18 | M0 | core | done |  |
| 6.2-19 | M0 | core | done |  |
| 6.2-20 | M0 | core | done |  |
| 6.2-21 | M0 | core | done |  |
| 6.2-22 | M0 | core | done |  |
| 6.2-23 | M0 | core | done |  |
| 6.3-01 | M0 | core | done |  |
| 6.3-02 | M0 | core | done |  |
| 6.3-03 | M0 | core | done |  |
| 6.3-04 | M0 | core | done |  |
| 6.3-05 | M0 | core | done |  |
| 6.3-06 | M0 | core | done |  |
| 6.3-07 | M0 | core | done |  |
| 6.3-08 | M0 | core | done |  |
| 6.4-01 | M0 | core | done |  |
| 6.4-02 | M0 | core | done |  |
| 6.4-03 | M0 | core | done |  |
| 6.4-04 | M0 | core | done |  |
| 6.4-05 | M0 | core | done |  |
| 6.4-06 | M0 | core | done |  |
| 6.4-07 | M0 | core | done |  |
| 6.4-08 | M0 | core | done |  |
| 7.1-01 | M1 | collector | done |  |
| 7.1-02 | M1 | collector | done |  |
| 7.1-03 | M1 | collector | done |  |
| 7.1-04 | M1 | collector | done |  |
| 7.1-05 | M1 | collector | done |  |
| 7.1-06 | M1 | collector | done |  |
| 7.1-07 | M1 | collector | done |  |
| 7.1-08 | M1 | collector | done |  |
| 7.1-09 | M1 | collector | done |  |
| 7.1-10 | M1 | collector | done |  |
| 7.1-11 | M1 | collector | done |  |
| 7.1-12 | M1 | collector | done |  |
| 7.1-13 | M1 | collector | done |  |
| 7.1-14 | M1 | collector | done |  |
| 7.1-15 | M1 | collector | done |  |
| 7.1-16 | M1 | collector | done |  |
| 7.1-17 | M1 | collector | done |  |
| 7.1-18 | M1 | collector | done |  |
| 7.1-19 | M1 | collector | done |  |
| 7.1-20 | M1 | collector | done |  |
| 7.1-21 | M1 | collector | done |  |
| 7.1-22 | M1 | collector | done |  |
| 7.1-23 | M1 | collector | done |  |
| 7.1-24 | M1 | collector | done |  |
| 7.1-25 | M1 | collector | done |  |
| 7.1-26 | M10 | collector | done |  |
| 7.1-27 | M10 | collector | done |  |
| 7.1-28 | M1 | collector | done |  |
| 7.1-29 | M10 | collector | done |  |
| 7.1-30 | M10 | collector | done |  |
| 7.1-31 | M10 | collector | done |  |
| 7.1-32 | M1 | collector | done |  |
| 7.1-33 | M1 | collector | done |  |
| 7.1-34 | M1 | collector | done | G-20 закрыт |
| 7.1-35 | M1 | collector | done |  |
| 7.1-36 | M1 | collector | done |  |
| 7.1-37 | M1 | collector | done |  |
| 7.1-38 | M1 | collector | done |  |
| 7.1-39 | M1 | collector | done |  |
| 7.1-40 | M1 | collector | done |  |
| 7.1-41 | M1 | collector | done |  |
| 7.1-42 | M1 | collector | done |  |
| 7.1-43 | M1 | collector | done |  |
| 7.1-44 | M1 | collector | done |  |
| 7.1-45 | M1 | collector | done |  |
| 7.1-46 | M1 | collector | done |  |
| 7.1-47 | M1 | collector | done |  |
| 7.1-48 | M1 | collector | done |  |
| 7.1-49 | M1 | collector | done |  |
| 7.1-50 | M1 | collector | done |  |
| 7.1-51 | M1 | collector | done |  |
| 7.1-52 | M1 | collector | done |  |
| 7.1-53 | M1 | collector | done |  |
| 7.1-54 | M1 | collector | done |  |
| 7.1-55 | M10 | collector | done |  |
| 7.1-56 | M10 | collector | done |  |
| 7.1-57 | M10 | collector | done |  |
| 7.1-58 | M10 | collector | done |  |
| 7.1-59 | M10 | collector | done |  |
| 7.1-60 | M10 | collector | done |  |
| 7.1-61 | M10 | collector | done |  |
| 7.1-62 | M10 | collector | done |  |
| 7.1-63 | M7 | collector | done |  |
| 7.1-64 | M1 | collector | done |  |
| 7.1-65 | M1 | collector | done |  |
| 7.1-66 | M1 | collector | done |  |
| 7.1-67 | M1 | collector | done |  |
| 7.1-68 | M1 | collector | done |  |
| 7.1-69 | M1 | collector | done |  |
| 7.1-70 | M1 | collector | done |  |
| 7.1-71 | M1 | collector | done |  |
| 7.1-72 | M1 | collector | done |  |
| 7.1-73 | M1 | collector | done |  |
| 7.1-74 | M1 | collector | done |  |
| 7.1-75 | M1 | collector | done |  |
| 7.1-76 | M1 | collector | done |  |
| 7.2-01 | M7 | smart_search | done |  |
| 7.2-02 | M7 | smart_search | done |  |
| 7.2-03 | M7 | smart_search | done |  |
| 7.2-04 | M7 | smart_search | done |  |
| 7.2-05 | M7 | smart_search | done |  |
| 7.2-06 | M7 | smart_search | done |  |
| 7.2-07 | M7 | smart_search | done |  |
| 7.2-08 | M7 | smart_search | done |  |
| 7.2-09 | M7 | smart_search | done |  |
| 7.2-10 | M7 | smart_search | done |  |
| 7.2-11 | M7 | smart_search | done |  |
| 7.2-12 | M7 | smart_search | done |  |
| 7.2-13 | M7 | smart_search | done |  |
| 7.2-14 | M7 | smart_search | done |  |
| 7.2-15 | M7 | smart_search | done |  |
| 7.2-16 | M7 | smart_search | done |  |
| 7.2-17 | M7 | smart_search | done |  |
| 7.2-18 | M7 | smart_search | done |  |
| 7.2-19 | M7 | smart_search | done |  |
| 7.2-20 | M7 | smart_search | done |  |
| 7.2-21 | M7 | smart_search | done |  |
| 7.2-22 | M7 | smart_search | done |  |
| 7.2-23 | M7 | smart_search | done |  |
| 7.2-24 | M7 | smart_search | done |  |
| 7.2-25 | M7 | smart_search | done |  |
| 7.2-26 | M7 | smart_search | done |  |
| 7.2-27 | M7 | smart_search | done |  |
| 7.2-28 | M7 | smart_search | done |  |
| 7.2-29 | M7 | smart_search | done |  |
| 7.2-30 | M7 | smart_search | done |  |
| 7.2-31 | M7 | smart_search | done |  |
| 7.2-32 | M7 | smart_search | done |  |
| 7.2-33 | M7 | smart_search | done |  |
| 7.2-34 | M7 | smart_search | done |  |
| 7.2-35 | M7 | smart_search | done |  |
| 7.2-36 | M7 | smart_search | done |  |
| 7.2-37 | M7 | smart_search | done |  |
| 7.2-38 | M7 | smart_search | done |  |
| 7.3-01 | M2 | knowledge | done |  |
| 7.3-02 | M2 | knowledge | done |  |
| 7.3-03 | M2 | knowledge | done |  |
| 7.3-04 | M2 | knowledge | done |  |
| 7.3-05 | M2 | knowledge | done |  |
| 7.3-06 | M2 | knowledge | done |  |
| 7.3-07 | M2 | knowledge | done |  |
| 7.3-08 | M2 | knowledge | done |  |
| 7.3-09 | M2 | knowledge | done |  |
| 7.3-10 | M2 | knowledge | done |  |
| 7.3-11 | M2 | knowledge | done |  |
| 7.3-12 | M2 | knowledge | done |  |
| 7.3-13 | M2 | knowledge | done |  |
| 7.3-14 | M2 | knowledge | done |  |
| 7.3-15 | M2 | knowledge | done |  |
| 7.3-16 | M2 | knowledge | done |  |
| 7.3-17 | M2 | knowledge | done |  |
| 7.3-18 | M2 | knowledge | done |  |
| 7.3-19 | M2 | knowledge | done |  |
| 7.3-20 | M2 | knowledge | done |  |
| 7.3-21 | M2 | knowledge | done |  |
| 7.3-22 | M2 | knowledge | done |  |
| 7.3-23 | M2 | knowledge | done |  |
| 7.3-24 | M2 | knowledge | done |  |
| 7.3-25 | M2 | knowledge | done |  |
| 7.3-26 | M2 | knowledge | done |  |
| 7.3-27 | M2 | knowledge | done |  |
| 7.3-28 | M2 | knowledge | done |  |
| 7.3-29 | M2 | knowledge | done |  |
| 7.3-30 | M2 | knowledge | done |  |
| 7.3-31 | M2 | knowledge | done |  |
| 7.3-32 | M2 | knowledge | done |  |
| 7.3-33 | M2 | knowledge | done |  |
| 7.3-34 | M2 | knowledge | done |  |
| 7.3-35 | M2 | knowledge | done |  |
| 7.3-36 | M2 | knowledge | done |  |
| 7.3-37 | M2 | knowledge | done |  |
| 7.3-38 | M2 | knowledge | done |  |
| 7.3-39 | M2 | knowledge | done |  |
| 7.3-40 | M2 | knowledge | done |  |
| 7.3-41 | M2 | knowledge | done |  |
| 7.3-42 | M2 | knowledge | done |  |
| 7.3-43 | M2 | knowledge | done |  |
| 7.3-44 | M2 | knowledge | done |  |
| 7.3-45 | M2 | knowledge | done |  |
| 7.3-46 | M2 | knowledge | done |  |
| 7.3-47 | M2 | knowledge | done |  |
| 7.3-48 | M2 | knowledge | done |  |
| 7.3-49 | M2 | knowledge | done |  |
| 7.3-50 | M2 | knowledge | done |  |
| 7.3-51 | M2 | knowledge | done |  |
| 7.3-52 | M2 | knowledge | done |  |
| 7.3-53 | M2 | knowledge | done |  |
| 7.3-54 | M2 H | knowledge | needs_human | инструмент готов (`verified`, PATCH `/v1/legal-texts/{id}`); 9 цитат `verified=false`, 4 из них — пересказ |
| 7.3-55 | M3 | knowledge | done |  |
| 7.3-56 | M3 | classificator | done |  |
| 7.3-57 | M2 | knowledge | done |  |
| 7.3-58 | M2 | knowledge | done |  |
| 7.3-59 | M2 | knowledge | done |  |
| 7.3-60 | M2 | knowledge | done |  |
| 7.3-61 | M2 | knowledge | done |  |
| 7.3-62 | M3 | knowledge | missing | G-30: `tikish`/`тикиш` в словаре gambling → `syn_moda_uz/3137` («kiyim tikish», #reklama) получает forbidden_topic 40, yellow |
| 7.4-01 | M3 | classificator | done |  |
| 7.4-02 | M3 | classificator | done |  |
| 7.4-03 | M9 | classificator | done | стек аудита, PaddleOCR в контейнере: `forbidden_topic` source=ocr, fragment KAZINO, bbox [46,198,469,295] |
| 7.4-04 | M3 | classificator | done |  |
| 7.4-05 | M4 | classificator | done |  |
| 7.4-06 | M7 | classificator | done |  |
| 7.4-07 | M3 | classificator | done |  |
| 7.4-08 | M3 | classificator | done |  |
| 7.4-09 | M3 | classificator | done |  |
| 7.4-10 | M4 | classificator | partial | G-27: конечный домен после редиректа не учитывается при `post.captured.v1` (classificator раньше graph): пост со ссылкой `adhub.example/go/vitamax/` на заблокированный `vitamax.example` → 20 green, после ручного пересчёта 60 red |
| 7.4-11 | M4 | classificator | done |  |
| 7.4-12 | M4 | classificator | done |  |
| 7.4-13 | M7 | classificator | done |  |
| 7.4-14 | M7 | classificator | done |  |
| 7.4-15 | M3 | classificator | done |  |
| 7.4-16 | M3 | classificator | done |  |
| 7.4-17 | M3 | classificator | done |  |
| 7.4-18 | M3 | classificator | done |  |
| 7.4-19 | M3 | classificator | done |  |
| 7.4-20 | M3 | classificator | done |  |
| 7.4-21 | M3 | classificator | done |  |
| 7.4-22 | M3 | classificator | done |  |
| 7.4-23 | M3 | classificator | done |  |
| 7.4-24 | M4 | classificator | partial | G-27: промокод в 3 каналах — ни один пост не получил `shared_promo_or_bot` при обработке `post.captured.v1` (после ручного пересчёта — все три) |
| 7.4-25 | M4 | classificator | done |  |
| 7.4-26 | M3 | classificator | done |  |
| 7.4-27 | M3 | classificator | done |  |
| 7.4-28 | M3 | classificator | done |  |
| 7.4-29 | M3 | classificator | done |  |
| 7.4-30 | M3 | classificator | done |  |
| 7.4-31 | M3 | classificator | done |  |
| 7.4-32 | M3 | classificator | done |  |
| 7.4-33 | M3 | classificator | done |  |
| 7.4-34 | M3 | classificator | done |  |
| 7.4-35 | M3 | classificator | done |  |
| 7.4-36 | M3 | classificator | done |  |
| 7.4-37 | M3 | classificator | done |  |
| 7.4-38 | M3 | classificator | done |  |
| 7.4-39 | M3 | classificator | done |  |
| 7.4-40 | M3 | classificator | done |  |
| 7.4-41 | M3 | classificator | done |  |
| 7.4-42 | M3 | classificator | done |  |
| 7.4-43 | M3 | classificator | done |  |
| 7.4-44 | M3 | classificator | done |  |
| 7.4-45 | M3 | classificator | done |  |
| 7.4-46 | M3 | classificator | done |  |
| 7.4-47 | M3 | classificator | done |  |
| 7.4-48 | M3 | classificator | done |  |
| 7.4-49 | M9 | classificator | done |  |
| 7.4-50 | M3 | classificator | done |  |
| 7.4-51 | M3 | classificator | done |  |
| 7.4-52 | M3 | classificator | done |  |
| 7.4-53 | M3 | classificator | done |  |
| 7.4-54 | M3 | classificator | done |  |
| 7.4-55 | M3 | classificator | done |  |
| 7.4-56 | M3 | classificator | done |  |
| 7.4-57 | M7 | classificator | done |  |
| 7.4-58 | M4 | classificator | done |  |
| 7.4-59 | M3 | classificator | done |  |
| 7.4-60 | M5 | classificator | missing | этап M5 не начат (вызов `cases.service.upsert_from_signal` готов) |
| 7.4-61 | M4 | classificator | done |  |
| 7.4-62 | M12 | classificator | done | в контейнере: 61 метка → отчёт, 7 черновиков `status=draft`, активные правила не изменены, повтор — 0 новых |
| 7.4-63 | M12 | classificator | done |  |
| 7.4-64 | M12 | classificator | done |  |
| 7.4-65 | M12 | classificator | done |  |
| 7.4-66 | M12 | classificator | done |  |
| 7.4-67 | M3 | classificator | done | проверено сквозным прогоном с настоящими PDQ/CLIP: после `case.confirmed.v1` пост `syn_qiziqarli/492` → 95 red (сходство 95.49) |
| 7.4-68 | M3 | classificator | done |  |
| 7.4-69 | M3 | classificator | done |  |
| 7.4-70 | FIN | classificator | done |  |
| 7.4-71 | M3 | classificator | done |  |
| 7.4-72 | M3 | classificator | done |  |
| 7.4-73 | M10 | classificator | done |  |
| 7.4-74 | M3 | classificator | done |  |
| 7.4-75 | M4 | classificator | done |  |
| 7.4-76 | M5 | classificator | done |  |
| 7.4-77 | M3 | classificator | done |  |
| 7.4-78 | M3 | classificator | done |  |
| 7.4-79 | M3 | classificator | done |  |
| 7.5-01 | M4 | graph | done |  |
| 7.5-02 | M4 | graph | done |  |
| 7.5-03 | M9 | graph | done |  |
| 7.5-04 | M4 | graph | done |  |
| 7.5-05 | M4 | graph | done |  |
| 7.5-06 | M4 | graph | done |  |
| 7.5-07 | M4 | graph | done |  |
| 7.5-08 | M4 | graph | done |  |
| 7.5-09 | M4 | graph | done |  |
| 7.5-10 | M4 | graph | done |  |
| 7.5-11 | M4 | graph | done |  |
| 7.5-12 | M4 | graph | done |  |
| 7.5-13 | M4 | graph | done |  |
| 7.5-14 | M4 | graph | done |  |
| 7.5-15 | M4 | graph | done |  |
| 7.5-16 | M4 | graph | done |  |
| 7.5-17 | M4 | graph | done |  |
| 7.5-18 | M4 | graph | done |  |
| 7.5-19 | M8 | graph | done |  |
| 7.5-20 | M8 | synthetic_sandbox | done | G-19 закрыт: по умолчанию ждёт ровно 10 с (замер 10,07 с) |
| 7.5-21 | M8 | synthetic_sandbox | done |  |
| 7.5-22 | M8 | synthetic_sandbox | done |  |
| 7.5-23 | M8 | synthetic_sandbox | done |  |
| 7.5-24 | M8 | synthetic_sandbox | done |  |
| 7.5-25 | M8 | synthetic_sandbox | done |  |
| 7.5-26 | M8 | graph | done | стек аудита, настоящая песочница: `screenshot_sha256` у 19 доменов |
| 7.5-27 | M4 | graph | done |  |
| 7.5-28 | M4 | graph | done |  |
| 7.5-29 | M4 | graph | done |  |
| 7.5-30 | M4 | graph | done |  |
| 7.5-31 | M4 | graph | done |  |
| 7.5-32 | M4 | graph | done |  |
| 7.5-33 | M4 | graph | done |  |
| 7.5-34 | M4 | graph | done |  |
| 7.5-35 | M4 | graph | done |  |
| 7.5-36 | M4 | graph | done |  |
| 7.5-37 | M4 | graph | done |  |
| 7.5-38 | M4 | graph | done |  |
| 7.5-39 | M4 | graph | done |  |
| 7.5-40 | M4 | graph | done |  |
| 7.5-41 | M4 | graph | done |  |
| 7.5-42 | M4 | graph | done |  |
| 7.5-43 | M4 | graph | done |  |
| 7.5-44 | M4 | graph | done |  |
| 7.5-45 | M4 | graph | done |  |
| 7.5-46 | M4 | graph | done |  |
| 7.5-47 | M4 | graph | done |  |
| 7.5-48 | M4 | graph | done |  |
| 7.5-49 | M4 | graph | done |  |
| 7.5-50 | M4 | graph | done |  |
| 7.5-51 | M4 | graph | done |  |
| 7.5-52 | M4 | graph | done |  |
| 7.5-53 | M4 | graph | done |  |
| 7.5-54 | M4 | graph | done |  |
| 7.5-55 | M4 | graph | done |  |
| 7.5-56 | M4 | graph | done |  |
| 7.5-57 | M4 | graph | done |  |
| 7.5-58 | M8 | graph | done |  |
| 7.5-59 | M4 | graph | done |  |
| 7.5-60 | M4 | graph | done |  |
| 7.5-61 | M4 | graph | done |  |
| 7.5-62 | M4 | graph | done |  |
| 7.5-63 | M4 | graph | done |  |
| 7.5-64 | M4 | graph | done |  |
| 7.5-65 | M4 | graph | done |  |
| 7.5-66 | M4 | graph | done |  |
| 7.5-67 | M4 | graph | done |  |
| 7.5-68 | M4 | graph | done |  |
| 7.5-69 | M4 | graph | done |  |
| 7.5-70 | M4 | graph | done |  |
| 7.5-71 | M4 | graph | done |  |
| 7.5-72 | M4 | graph | done |  |
| 7.5-73 | M4 | graph | done |  |
| 7.5-74 | M4 | graph | done |  |
| 7.5-75 | M4 | graph | done |  |
| 7.5-76 | M4 | graph | done |  |
| 7.5-77 | M7 | graph | done |  |
| 7.5-78 | M7 | graph | done |  |
| 7.5-79 | M4 | graph | done |  |
| 7.5-80 | M4 | graph | done |  |
| 7.5-81 | M7 | graph | done |  |
| 7.5-82 | M7 | graph | done |  |
| 7.5-83 | M4 | graph | done |  |
| 7.5-84 | M4 | graph | done |  |
| 7.5-85 | M4 | graph | done |  |
| 7.5-86 | M4 | graph | done |  |
| 7.5-87 | M4 | graph | done |  |
| 7.5-88 | M4 | graph | done |  |
| 7.5-89 | M4 | graph | done |  |
| 7.5-90 | M4 | graph | done |  |
| 7.5-91 | M4 | graph | partial | G-31: «Регистратор домена домена …», «(зеркало заблокированного: —)» у не-зеркал |
| 7.5-92 | M4 | graph | done |  |
| 7.5-93 | M4 | graph | done |  |
| 7.5-94 | M4 | graph | done |  |
| 7.5-95 | FIN | graph | done |  |
| 7.5-96 | FIN | graph | done |  |
| 7.5-97 | FIN | graph | done |  |
| 7.5-98 | M4 | graph | done |  |
| 7.5-99 | M4 | graph | done |  |
| 7.5-100 | M4 | graph | done |  |
| 7.5-101 | M4 | graph | done |  |
| 7.5-102 | M4 | graph | done |  |
| 7.5-103 | M4 | graph | partial | G-26: тест зелёный только с эмуляцией `ad.flagged.v1`; в настоящем конвейере (`make demo`) — 1 кластер из 3 (сети B и C не получают red); `POST /v1/clusters/rebuild` даёт 3 |
| 7.5-104 | M4 | graph | done |  |
| 7.5-105 | M4 | graph | done | стек аудита: `luckyspin-win.example` → mirror (mirror_of luckyspin.example), `domain.status_changed.v1` |
| 7.5-106 | M4 | graph | done |  |
| 7.5-107 | M4 | graph | done |  |
| 7.5-108 | M7 | graph | done |  |
| 7.5-109 | M4 | graph | done |  |
| 7.5-110 | M4 | graph | done |  |
| 7.5-111 | M4 | graph | done |  |
| 7.5-112 | M4 | graph | done |  |
| 7.5-113 | M4 | graph | done |  |
| 7.5-114 | M4 | graph | missing | G-31 |
| 7.6-01 | M5 | cases | missing | этап не начат |
| 7.6-02 | M5 | cases | missing | этап не начат |
| 7.6-03 | M5 | cases | missing | этап не начат |
| 7.6-04 | M5 | cases | missing | этап не начат |
| 7.6-05 | M5 | cases | missing | этап не начат |
| 7.6-06 | M5 | cases | missing | этап не начат |
| 7.6-07 | M5 | cases | missing | этап не начат |
| 7.6-08 | M5 | cases | missing | этап не начат |
| 7.6-09 | M5 | cases | missing | этап не начат |
| 7.6-10 | M5 | cases | missing | этап не начат |
| 7.6-11 | M5 | cases | missing | этап не начат |
| 7.6-12 | M5 | cases | missing | этап не начат |
| 7.6-13 | M5 | cases | missing | этап не начат |
| 7.6-14 | M5 | cases | missing | этап не начат |
| 7.6-15 | M5 | cases | missing | этап не начат |
| 7.6-16 | M5 | cases | missing | этап не начат |
| 7.6-17 | M5 | cases | missing | этап не начат |
| 7.6-18 | M5 | cases | missing | этап не начат |
| 7.6-19 | M5 | cases | missing | этап не начат |
| 7.6-20 | M5 | cases | missing | этап не начат |
| 7.6-21 | M5 | cases | missing | этап не начат |
| 7.6-22 | M5 | cases | missing | этап не начат |
| 7.6-23 | M5 | cases | missing | этап не начат |
| 7.6-24 | M5 | cases | missing | этап не начат |
| 7.6-25 | M5 | cases | missing | этап не начат |
| 7.6-26 | M5 | cases | missing | этап не начат |
| 7.6-27 | M5 | cases | missing | этап не начат |
| 7.6-28 | M5 | cases | missing | этап не начат |
| 7.6-29 | M5 | cases | missing | этап не начат |
| 7.6-30 | M5 | cases | missing | этап не начат |
| 7.6-31 | M5 | cases | missing | этап не начат |
| 7.6-32 | M5 | cases | missing | этап не начат |
| 7.6-33 | M5 | cases | missing | этап не начат |
| 7.6-34 | M5 | cases | missing | этап не начат |
| 7.6-35 | M5 | cases | missing | этап не начат |
| 7.6-36 | M5 | cases | missing | этап не начат |
| 7.6-37 | M5 | cases | missing | этап не начат |
| 7.6-38 | M5 | cases | missing | этап не начат |
| 7.6-39 | M5 | cases | missing | этап не начат |
| 7.6-40 | M5 | cases | missing | этап не начат |
| 7.6-41 | M5 | cases | missing | этап не начат |
| 7.6-42 | M8 | cases | missing | этап не начат |
| 7.6-43 | M5 | cases | missing | этап не начат |
| 7.6-44 | M5 | cases | missing | этап не начат |
| 7.6-45 | M5 | cases | missing | этап не начат |
| 7.6-46 | M5 | cases | missing | этап не начат |
| 7.6-47 | M5 | cases | missing | этап не начат |
| 7.6-48 | M5 | cases | missing | этап не начат |
| 7.6-49 | M5 | cases | missing | этап не начат |
| 7.6-50 | M5 | cases | missing | этап не начат |
| 7.6-51 | M5 | cases | missing | этап не начат |
| 7.6-52 | M7 | cases | missing | этап не начат |
| 7.6-53 | M5 | cases | missing | этап не начат |
| 7.6-54 | M5 | cases | missing | этап не начат |
| 7.6-55 | M5 | cases | missing | этап не начат |
| 7.6-56 | M5 | cases | missing | этап не начат |
| 7.6-57 | M5 | cases | missing | этап не начат |
| 7.6-58 | M5 | cases | missing | этап не начат |
| 7.6-59 | M10 | cases | missing | этап не начат |
| 7.6-60 | M5 | cases | missing | этап не начат |
| 7.6-61 | M5 | cases | missing | этап не начат |
| 7.6-62 | M5 | cases | missing | этап не начат |
| 7.6-63 | M5 | cases | missing | этап не начат |
| 7.6-64 | M5 | cases | missing | этап не начат |
| 7.7-01 | M11 | integrator | missing | этап не начат |
| 7.7-02 | M11 | integrator | missing | этап не начат |
| 7.7-03 | M11 | integrator | missing | этап не начат |
| 7.7-04 | M11 | integrator | missing | этап не начат |
| 7.7-05 | M11 | integrator | missing | этап не начат |
| 7.7-06 | M11 | integrator | missing | этап не начат |
| 7.7-07 | M11 | integrator | missing | этап не начат |
| 7.7-08 | M11 | integrator | missing | этап не начат |
| 7.7-09 | M11 | integrator | missing | этап не начат |
| 7.7-10 | M11 | integrator | missing | этап не начат |
| 7.7-11 | M11 | integrator | missing | этап не начат |
| 7.7-12 | M11 | integrator | missing | этап не начат |
| 7.7-13 | M11 | integrator | missing | этап не начат |
| 7.7-14 | M11 | integrator | missing | этап не начат |
| 7.7-15 | M11 | integrator | missing | этап не начат |
| 7.7-16 | M11 | integrator | missing | этап не начат |
| 7.7-17 | M11 | integrator | missing | этап не начат |
| 7.7-18 | M11 | integrator | missing | этап не начат |
| 7.7-19 | M11 | integrator | missing | этап не начат |
| 7.7-20 | M11 | integrator | missing | этап не начат |
| 7.7-21 | M11 | integrator | missing | этап не начат |
| 7.7-22 | M11 | integrator | missing | этап не начат |
| 7.7-23 | M11 | integrator | missing | этап не начат |
| 7.7-24 | M11 | integrator | missing | этап не начат |
| 7.8-01 | M9 | inference | done |  |
| 7.8-02 | M9 | inference | partial | адаптер проверен на подменённой сессии; реальных моделей Xattot нет (needs_human: источник моделей) |
| 7.8-03 | M9 | inference | done |  |
| 7.8-04 | M9 | inference | done |  |
| 7.8-05 | M7 | inference | done |  |
| 7.8-06 | M7 | inference | done |  |
| 7.8-07 | M7 | inference | done |  |
| 7.8-08 | M7 | inference | done |  |
| 7.8-09 | M7 | inference | done |  |
| 7.8-10 | M7 | inference | done |  |
| 7.8-11 | M7 | inference | done |  |
| 7.8-12 | M7 | integration | done | G-17 закрыт: веса в /opt/models, `--network none` → exit 0 |
| 7.8-13 | M7 | inference | done |  |
| 7.8-14 | M7 | inference | done |  |
| 7.8-15 | M7 | inference | done |  |
| 7.8-16 | M7 | integration | done | G-17 закрыт; проверено на linux/arm64 (amd64 не проверялся — нет машины) |
| 7.8-17 | M9 | integration | done | раунд 3: образ пересобран из текущего кода, `check_inference.py --require-ocr` → exit 0 (в т.ч. при 2 ядрах) |
| 7.8-18 | M9 | inference | done | G-23 закрыт: KAZINO (46,198,469,295), BONUS (63,392,256,450), 200% (294,392,449,450); `tests/inference/test_ocr_banner_real.py` |
| 7.8-19 | M9 | inference | done | G-21, G-22 закрыты: без env OCR-тесты не пропускаются; `cpu_threads=min(ядер,8)` |
| 7.8-20 | M9 | integration | done | G-25 закрыт: README и CHANGELOG описывают рабочий OCR; `tests/integration/test_docs_state.py` |
| 7.9-01 | M6 | frontend | missing | этап не начат |
| 7.9-02 | M6 | frontend | missing | этап не начат |
| 7.9-03 | M6 | frontend | missing | этап не начат |
| 7.9-04 | M7 | frontend | missing | этап не начат |
| 7.9-05 | M6 | frontend | missing | этап не начат |
| 7.9-06 | M6 | frontend | missing | этап не начат |
| 7.9-07 | M6 | frontend | missing | этап не начат |
| 7.9-08 | M6 | frontend | missing | этап не начат |
| 7.9-09 | M6 | frontend | missing | этап не начат |
| 7.9-10 | M6 | frontend | missing | этап не начат |
| 7.9-11 | M6 | frontend | missing | этап не начат |
| 7.9-12 | M6 | frontend | missing | этап не начат |
| 7.9-13 | M6 | frontend | missing | этап не начат |
| 7.9-14 | M6 | frontend | missing | этап не начат |
| 7.9-15 | M9 | frontend | missing | этап не начат |
| 7.9-16 | M8 | frontend | missing | этап не начат |
| 7.9-17 | M10 | frontend | missing | этап не начат |
| 7.9-18 | M6 | frontend | missing | этап не начат |
| 7.9-19 | M6 | integration | missing | этап не начат |
| 7.9-20 | M6 | frontend | missing | этап не начат |
| 7.9-21 | M6 | frontend | missing | этап не начат |
| 8-01 | M1 | collector | done |  |
| 8-02 | M7 | smart_search | done |  |
| 8-03 | M3 | classificator | done |  |
| 8-04 | M4 | graph | done |  |
| 8-05 | M1 | collector | done |  |
| 8-06 | M3 | classificator | done |  |
| 8-07 | M10 | collector | done |  |
| 8-08 | M10 | classificator | missing | этап не начат |
| 8-09 | M10 | cases | missing | этап не начат |
| 8-10 | M7 | smart_search | done |  |
| 8-11 | M4 | graph | done |  |
| 8-12 | M7 | collector | done |  |
| 8-13 | M7 | smart_search | done |  |
| 8-14 | M7 | classificator | done |  |
| 8-15 | M7 | graph | done |  |
| 8-16 | M2 | knowledge | done |  |
| 8-17 | M3 | classificator | done |  |
| 8-18 | M3 | classificator | done |  |
| 8-19 | M4 | graph | done |  |
| 8-20 | M5 | cases | missing | этап не начат |
| 8-21 | M4 | graph | done |  |
| 8-22 | M4 | classificator | done |  |
| 8-23 | M4 | graph | done |  |
| 8-24 | M5 | cases | missing | этап не начат |
| 8-25 | M4 | graph | done |  |
| 8-26 | M4 | classificator | done |  |
| 8-27 | M11 | integrator | missing | этап не начат |
| 8-28 | M5 | cases | missing | этап не начат |
| 8-29 | M5 | cases | missing | этап не начат |
| 8-30 | M5 | classificator | missing | этап не начат |
| 8-31 | M11 | integrator | missing | этап не начат |
| 8-32 | M5 | cases | missing | этап не начат |
| 8-33 | M11 | integrator | missing | этап не начат |
| 8-34 | FIN | integration | missing | этап не начат |
| 8-35 | FIN | integration | missing | этап не начат |
| 8-36 | M3 | classificator | done |  |
| 8-37 | FIN | integration | missing | этап не начат |
| 8-38 | M4 | core | missing | G-27: `MODULE_ORDER`: classificator раньше graph |
| 9-01 | M4 | synthetic_sandbox | done |  |
| 9-02 | M4 | synthetic_sandbox | done |  |
| 9-03 | M4 | synthetic_sandbox | done |  |
| 9-04 | M4 | synthetic_sandbox | done |  |
| 9-05 | M4 | synthetic_sandbox | done | сети есть; автоматическая кластеризация B и C — см. 9-27 |
| 9-06 | M4 | synthetic_sandbox | done |  |
| 9-07 | M4 | synthetic_sandbox | done |  |
| 9-08 | M4 | synthetic_sandbox | done |  |
| 9-09 | M7 | synthetic_sandbox | done |  |
| 9-10 | M7 | synthetic_sandbox | done |  |
| 9-11 | M7 | synthetic_sandbox | done |  |
| 9-12 | M4 | synthetic_sandbox | done |  |
| 9-13 | M4 | synthetic_sandbox | done |  |
| 9-14 | M4 | synthetic_sandbox | done |  |
| 9-15 | M4 | synthetic_sandbox | done |  |
| 9-16 | M8 | synthetic_sandbox | done |  |
| 9-17 | M5 | integration | missing | этап не начат |
| 9-18 | M5 | integration | missing | этап не начат |
| 9-19 | M5 | integration | missing | этап не начат |
| 9-20 | M5 | integration | missing | этап не начат |
| 9-21 | M5 | integration | missing | этап не начат |
| 9-22 | FIN H | integration | needs_human | инструменты — на своём этапе |
| 9-23 | M9 | synthetic_sandbox | done |  |
| 9-24 | M4 | synthetic_sandbox | done |  |
| 9-25 | M4 | synthetic_sandbox | done | G-15 закрыт: 20 каналов syn_ с enabled=false, за прогон воркера 0 запросов к syn_ из load() |
| 9-26 | M4 | collector | done | G-24 закрыт: 3 события `source.discovered.v1` с `syn_…` → каналы enabled=false, запросов к t.me/s/syn_ — 0 |
| 9-27 | M4 | synthetic_sandbox | missing | G-26: сети B (55) и C (45) не выше yellow |
| 10-01 | FIN | integration | missing | этап не начат |
| 10-02 | M0 | integration | done |  |
| 10-03 | M0 | integration | done |  |
| 10-04 | M5 | cases | missing | этап не начат |
| 10-05 | M8 | integration | done |  |
| 10-06 | M8 | synthetic_sandbox | done |  |
| 10-07 | M8 | synthetic_sandbox | done |  |
| 10-08 | M8 | synthetic_sandbox | done |  |
| 10-09 | M4 | graph | done |  |
| 10-10 | M5 | graph | missing | этап не начат |
| 10-11 | M0 | core | done |  |
| 10-12 | M0 | core | done |  |
| 10-13 | FIN | integration | missing | этап не начат |
| 10-14 | M0 | integration | done |  |
| 10-15 | FIN | integration | missing | этап не начат |
| 10-16 | FIN | integration | missing | этап не начат |
| 10-17 | M0 | integration | done |  |
| 10-18 | M0 | integration | done |  |
| 10-19 | M11 | integrator | missing | этап не начат |
| 10-20 | M4 | graph | done |  |
| 11-01 | M0 | core | done |  |
| 11-02 | M4 | graph | done |  |
| 11-03 | M3 | classificator | done |  |
| 11-04 | M4 | graph | done |  |
| 11-05 | M7 | smart_search | done |  |
| 11-06 | M0 | core | done |  |
| 11-07 | M5 | integration | missing | этап не начат |
| 11-08 | M5 | integration | missing | этап не начат |
| 11-09 | M5 | integration | missing | этап не начат |
| 11-10 | M5 | integration | missing | этап не начат |
| 11-11 | M0 | core | done |  |
| 11-12 | M1 | collector | done |  |
| 11-13 | FIN | integration | missing | этап не начат |
| 11-14 | FIN | integration | missing | этап не начат |
| 11-15 | FIN | integration | missing | этап не начат |
| 11-16 | FIN | integration | missing | этап не начат |
| 11-17 | FIN | integration | missing | этап не начат |
| 11-18 | FIN | integration | missing | этап не начат |
| 11-19 | FIN | integration | missing | этап не начат |
| 11-20 | FIN | integration | missing | этап не начат |
| 11-21 | FIN H | integration | needs_human | инструменты — на своём этапе |
| 11-22 | FIN | integration | missing | этап не начат |
| 11-23 | M4 | integration | missing | G-28: теста полного конвейера со всеми модулями нет |
| 12-01 | FIN H | integrator | needs_human | инструменты — на своём этапе |
| 12-02 | FIN H | knowledge | needs_human | инструменты — на своём этапе |
| 12-03 | FIN H | graph | needs_human | инструменты — на своём этапе |
| 12-04 | FIN H | graph | needs_human | инструменты — на своём этапе |
| 12-05 | FIN H | integrator | needs_human | инструменты — на своём этапе |
| 12-06 | FIN | integration | missing | этап не начат |
| 13-01 | M0 | core | done |  |
| 13-02 | M0 | integration | done | раунд 2: make up = exit 0; все сервисы Up/healthy, worker-collector не перезапускается |
| 13-03 | M0 | integration | done | G-14 закрыт |
| 13-04 | M0 | core | done |  |
| 13-05 | M1 | collector | done |  |
| 13-06 | M1 | collector | done | раунд 3, стек аудита из текущего кода: 54/54 канала, 2778 постов + 30 заглушек, дублей 0, 429 не было |
| 13-07 | M2 | knowledge | done |  |
| 13-08 | M3 | classificator | done |  |
| 13-09 | M4 | graph | partial | G-26: зеркало есть; кластеров в настоящем конвейере 1 из 3 |
| 13-10 | M4 | graph | done |  |
| 13-11 | M5 | cases | missing | этап не начат |
| 13-12 | M6 | frontend | missing | этап не начат |
| 13-13 | M7 | smart_search | done |  |
| 13-14 | M8 | graph | missing | этап не начат |
| 13-15 | M9 | frontend | partial | сигнал с `source=ocr` и `bbox` готов; рамка во фронте — M6 |
| 13-16 | M10 | collector | partial | collector и API готовы (проверено на реальных пропусках); фронт — M6 |
| 13-17 | M11 | integrator | missing | этап не начат |
| 13-18 | M12 | classificator | done |  |
| 13-19 | M0 | integration | done |  |
| 13-20 | M1 | integration | done | G-16 закрыт |
| 13-21 | M2 | integration | done | G-16 закрыт |
| 13-22 | M3 | integration | missing | G-29: в `CHANGELOG.md` нет записи M3 (фрагмент `changelog.d/classificator.md` не сведён) |
| 13-23 | M4 | integration | missing | G-29: нет записи M4 (`changelog.d/graph.md`) |
| 13-24 | M5 | integration | missing | этап не начат |
| 13-25 | M6 | integration | missing | этап не начат |
| 13-26 | M7 | integration | partial | G-29: запись M7 только про inference; модуль smart_search (`changelog.d/smart_search.md`) не сведён |
| 13-27 | M8 | integration | done | G-16 закрыт |
| 13-28 | M9 | integration | partial | G-29: запись M9 только про inference; признаки по OCR с bbox в classificator не упомянуты |
| 13-29 | M10 | integration | done | G-16 закрыт |
| 13-30 | M11 | integration | missing | этап не начат |
| 13-31 | M12 | integration | missing | G-29: нет записи M12 |
| 13-32 | FIN | integration | missing | этап не начат |
| 13-33 | FIN | integration | missing | этап не начат |

Итого: всего пунктов 832 (раунд 3 ворот волны A: добавлен 7.8-20).
