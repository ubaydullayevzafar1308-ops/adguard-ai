# Kuzatuv — техническое задание на MVP

Версия 1.0 · 3 декабря 2026 · Хакатон FairTech, трек AI-17 «Aldamchi reklamani aniqlash»
Code freeze: **3 декабря 2026, 14:00 (Ташкент)**

Kuzatuv находит недобросовестную рекламу в публичных Telegram-каналах и на сайтах, склеивает её в сети по общим уликам и отдаёт инспектору Комитета очередь с доказательствами. Решение о нарушении всегда принимает человек.

---

## 0. Как работать с этим документом (для Claude Code)

1. Читай документ целиком один раз, затем делай работу **по этапам из раздела 13**, по порядку. Не начинай следующий этап, пока не выполнены критерии приёмки текущего.
2. Каждый модуль — отдельная папка в `kuzatuv/`. **Модуль не импортирует `models.py` другого модуля.** Данные соседа — только через его `service.py` или через событие.
3. Не добавляй зависимостей, которых нет в разделе 3, без явной причины в комментарии к коммиту.
4. **Запрещено:** LLM, вызовы внешних AI API, ключи OpenAI/Anthropic/Google и подобные; вход в аккаунты Telegram или Instagram; сбор адресов, локаций, паспортных данных людей.
5. Все тексты интерфейса — на русском, данные — как есть (узбекский латиница/кириллица, русский).
6. После каждого этапа: `make test` зелёный, `docker compose up` поднимается с нуля, короткая запись в `CHANGELOG.md`.
7. Если требование неясно — выбери самый простой вариант, оставь `# TODO(вопрос):` и продолжай.

---

## 1. Цель и рамки MVP

### Что должно работать на демо (3 минуты)

1. Очередь инспектора: пост с высоким баллом и списком сработавших признаков.
2. «Похожие» — та же кампания в N каналах (по картинке и тексту).
3. «Профиль сети» — общие улики (ID Метрики, промокод, бот), уверенность, роли узлов.
4. «Сайты» — зеркало заблокированного домена, выгрузка для запроса на блокировку.
5. Карточка нарушения: подсвеченный фрагмент рекламы + **цитата статьи закона** + кнопки «Подтвердить / Отклонить» + скачивание пакета доказательств.

### В рамках MVP

- Источники: публичные Telegram-каналы через `t.me/s/<channel>`, сайты из ссылок в постах.
- Модули: collector, smart-search, knowledge, classificator (скоринг), graph, cases, integrator (импорт/экспорт CSV/XLSX), inference (CPU).
- Один Postgres, своя схема на модуль. Файлы — локальный диск за интерфейсом `BlobStore` (MinIO опционально).
- Аутентификация: один статический токен (Keycloak — после MVP).

### Вне MVP (не делать)

LLM и RAG с генерацией; Instagram; Keycloak/OneID/E-IMZO/МИП; Kubernetes; RabbitMQ (используем outbox в Postgres); MLflow; дообучение OCR; графовые нейросети.

---

## 2. Принципы (обязательны)

| Принцип | Как это выглядит в коде |
|---|---|
| ИИ только подаёт сигнал, решает человек (ЗРУ-1115) | У сигнала нет статуса «нарушение». Статус `confirmed` у дела ставится только запросом с ролью `inspector` |
| Каждый балл объясним и воспроизводим | В сигнале хранятся: список признаков с весами, фрагменты, `rule_set_version` |
| Только публичные данные | Краулер ходит только на `t.me/s` и по ссылкам из постов, без авторизации |
| Профиль сети, а не человека | В графе нет узлов «человек». Телефоны — только HMAC-хеш, на экране маска `+998 90 ***-**-12` |
| Доказательство собирается в момент сбора | Сырой HTML и картинка сохраняются сразу, с SHA-256 и временем |
| Владение данными | В таблицы пишет только модуль-хозяин |
| Идемпотентность | Ключ поста `(channel_id, message_id)`, ключ события `event_id`; повторная обработка не создаёт дублей |

---

## 3. Стек

| Слой | Выбор |
|---|---|
| Язык | Python 3.12 |
| API | FastAPI, Pydantic v2, Uvicorn |
| БД | PostgreSQL 16 + pgvector, SQLAlchemy 2 (async), Alembic |
| HTTP-клиент, парсинг | httpx, selectolax |
| Планировщик | APScheduler |
| Браузер-песочница | Playwright (Chromium) в отдельном контейнере |
| Картинки | Pillow, pdqhash, open_clip (ViT-B-32, CPU), onnxruntime |
| OCR | Xattot (ONNX, CPU); запасной — PaddleOCR |
| Текст | rapidfuzz (нечёткое совпадение), datasketch (MinHash) |
| Граф | networkx |
| Веса | scikit-learn (логистическая регрессия) |
| Экспорт | openpyxl, reportlab (PDF-акт) |
| Тесты | pytest, pytest-asyncio, respx (мок httpx) |
| Качество | ruff, mypy (по возможности) |
| Запуск | Docker Compose |
| Фронт | существующий HTML-прототип `frontend/index.html`; функция `makePosts()` заменяется на `fetch` к API |

---

## 4. Структура репозитория

```text
kuzatuv/
  core/
    config.py          # настройки из env (pydantic-settings)
    db.py              # engine, session, схемы
    events.py          # CloudEvent, publish() -> outbox, consumer loop
    ports.py           # интерфейсы BlobStore, OCR, ImageEmbedder, Hasher
    blob.py            # LocalBlobStore (и MinioBlobStore, если успеем)
    security.py        # проверка токена, роли, HMAC телефонов
    text.py            # нормализация текста (общая для всех модулей)
  collector/   smart_search/   knowledge/   classificator/
  graph/       cases/          integrator/  inference/
      models.py        # таблицы своей схемы
      service.py       # публичные функции модуля
      handlers.py      # реакции на события
      api.py           # роутер FastAPI (если есть)
  api/main.py          # сборка приложения, подключение роутеров
  workers/
    collector.py       # процесс опроса каналов
    pipeline.py        # процесс-потребитель событий
contracts/events/*.json  # JSON Schema каждого события
data/
  seeds/               # каналы, словари, правила, заблокированные домены
  synthetic/           # синтетика для тестов и демо
frontend/index.html
migrations/            # Alembic
tests/
docker-compose.yml  Makefile  .env.example  CHANGELOG.md
```

---

## 5. Инфраструктура

### docker-compose

| Сервис | Образ / команда | Порт |
|---|---|---|
| `postgres` | `pgvector/pgvector:pg16` | 5432 |
| `api` | `uvicorn kuzatuv.api.main:app` | 8000 |
| `worker-collector` | `python -m kuzatuv.workers.collector` | — |
| `worker-pipeline` | `python -m kuzatuv.workers.pipeline` | — |
| `sandbox` | Playwright, вызывается по HTTP только из pipeline | 8100 (внутренний) |
| `minio` (опционально) | `minio/minio` | 9000 |

Песочница в отдельной сети docker без доступа к `postgres`.

### Переменные окружения (`.env.example`)

```env
DATABASE_URL=postgresql+asyncpg://kuzatuv:kuzatuv@postgres:5432/kuzatuv
BLOB_DIR=/data/blobs
API_TOKEN_INSPECTOR=change-me-inspector
API_TOKEN_ADMIN=change-me-admin
PHONE_HMAC_SECRET=change-me-long-random
POLL_HOT_MINUTES=15
POLL_COLD_MINUTES=60
TME_MAX_RPM=20
SANDBOX_URL=http://sandbox:8100
SCORE_YELLOW=30
SCORE_RED=60
```

### Makefile

`make up`, `make down`, `make migrate`, `make seed`, `make test`, `make demo` (загрузка синтетики и прогон конвейера).

---

## 6. Общие компоненты (`core/`)

### 6.1 События: outbox

Таблица `core.outbox`:

| Поле | Тип |
|---|---|
| `id` | uuid (UUIDv7), PK |
| `type` | text, напр. `post.captured.v1` |
| `subject` | text, напр. `post/daryo/139781` |
| `data` | jsonb |
| `created_at` | timestamptz |
| `processed_at` | timestamptz null |
| `attempts` | int default 0 |
| `last_error` | text null |

- `publish(session, type, subject, data)` пишет строку **в той же транзакции**, что и данные.
- Потребитель (`workers/pipeline.py`) в цикле: `SELECT … FROM core.outbox WHERE processed_at IS NULL ORDER BY id LIMIT 50 FOR UPDATE SKIP LOCKED`, вызывает зарегистрированные обработчики, ставит `processed_at`. При ошибке `attempts += 1`, после 5 попыток — пропуск с `last_error`.
- Таблица `core.inbox(event_id, handler, processed_at)` — обработчик пропускает уже обработанное.
- Формат события — CloudEvents 1.0 (поля `specversion, id, type, source, subject, time, data`). Схемы в `contracts/events/`.

### 6.2 Нормализация текста (`core/text.py`)

`normalize(text) -> NormalizedText` возвращает `clean` и `flags`:

1. Узбекская кириллица → латиница (таблица: ў→o', қ→q, ғ→g', ҳ→h, ш→sh, ч→ch, ё→yo, ю→yu, я→ya, ц→ts и т.д.). Русский текст тоже транслитерируется для сравнения, оригинал хранится отдельно.
2. Нижний регистр; апострофы `ʻ ʼ ' ‘ ’ \`` → `'`.
3. Удаление символов внутри слов (`k@zino`, `к.а.з.и.н.о`, `к а з и н о` → `kazino`), замена гомоглифов (латинская `a` в кириллическом слове и наоборот).
4. `flags.mixed_script = True`, если в одном слове были и кириллица, и латиница; `flags.obfuscated = True`, если пункт 3 что-то изменил.

### 6.3 Порты (`core/ports.py`)

```python
class BlobStore(Protocol):
    async def put(self, data: bytes, content_type: str) -> str: ...   # возвращает sha256, путь = sha256
    async def get(self, sha256: str) -> bytes: ...

class OCR(Protocol):
    def read(self, image: bytes) -> list[OcrWord]: ...   # слово, уверенность, bbox

class ImageEmbedder(Protocol):
    def embed(self, image: bytes) -> list[float]: ...    # 512 чисел
```

`BlobStore.put` дедуплицирует по SHA-256: тот же файл не пишется дважды.

### 6.4 Безопасность (`core/security.py`)

- Заголовок `Authorization: Bearer <token>`; токены из env сопоставлены ролям `inspector`, `admin`.
- `hash_phone(raw) -> str` = HMAC-SHA256(`PHONE_HMAC_SECRET`, нормализованный номер `998XXXXXXXXX`).
- `mask_phone(raw) -> "+998 90 ***-**-12"`.

---

## 7. Модули

### 7.1 collector

**Назначение.** Работает 24/7: опрашивает каналы, сохраняет посты целиком, следит за изменениями и удалениями.

**Таблицы (`collector.*`)**

`channels`: `id`, `username` (unique), `title`, `subscribers`, `priority` (`hot`/`cold`), `enabled`, `source` (`seed`/`olx`/`discovered`/`committee`), `last_polled_at`, `created_at`.

`posts`: `id`, `channel_id`, `message_id`, unique `(channel_id, message_id)`, `published_at`, `edited_at`, `text_raw`, `text_html_sha256`, `text_sha256`, `views`, `has_reklama_mark`, `links` (jsonb, все href), `mentions` (jsonb), `media` (jsonb: список sha256 картинок), `first_seen_at`, `last_seen_at`, `deleted_from`, `deleted_to`, `gap_after_min`.

`post_checks`: `post_id`, `checked_at`, `result` (`ok`/`edited`/`deleted`/`album`).

**Логика**

1. Планировщик берёт каналы: `hot` раз в `POLL_HOT_MINUTES`, `cold` раз в `POLL_COLD_MINUTES`; общий лимит `TME_MAX_RPM` запросов в минуту, случайная задержка 0–3 с, при 429 — пауза 60 → 120 → 300 с.
2. `GET https://t.me/s/<username>`; история — `?before=<message_id>`. Парсинг selectolax: `data-post`, время, текст, просмотры, ссылки, картинки (URL из `style="background-image:url(...)"`).
3. Новый пост: HTML и картинки → `BlobStore`, строка в `posts`, событие `post.captured.v1`. Изменился `text_sha256` → `post.edited.v1`.
4. `has_reklama_mark`: в тексте есть `#reklama`, `reklama`, `реклама`, `#ad` (после нормализации).
5. `gap_after_min`: минуты до следующего поста канала.
6. Перепроверки: через 1, 24, 48 ч запрос `https://t.me/<username>/<id>?embed=1`. Ответ «Post not found» → `deleted_*` и событие `post.deleted.v1`. Альбом отличать по наличию медиа-группы в ответе.
7. Пропуски в номерах: для соседних `a < k < b` без поста `k` — проверка `embed` для `k`; если не найден — запись-заглушка `posts` с `deleted_from=published_at(a)`, `deleted_to=published_at(b)`.
8. Подписка на `source.discovered.v1`: добавить канал с `source='discovered'`, `priority='hot'`.

**API**: `GET/POST/PATCH /v1/channels`, `GET /v1/posts?channel=&since=`.

**Приёмка**: на сохранённом HTML-фикстуре `t.me/s/daryo` парсер извлекает ≥ 15 постов со всеми полями; повторный опрос не создаёт дублей; при 429 краулер ждёт.

### 7.2 smart_search

**Назначение.** Находит всю кампанию по одной рекламе. Сам не краулит.

**Таблицы (`smart_search.*`)**

`image_index`: `media_sha256` PK, `post_id`, `pdq` bit(256), `pdq_quality` int, `clip` vector(512).
`text_index`: `post_id` PK, `minhash` bytea, `text_norm`.
`creative_groups`: `id`, `created_at`; `creative_group_members`: `group_id`, `post_id`, `similarity`.

**Логика**

1. На `post.captured.v1`: для каждой картинки PDQ (через inference) и CLIP-эмбеддинг; MinHash (128 перестановок, шинглы по 3 слова) нормализованного текста + OCR-текста.
2. Сходство картинок: `sim = 0.35 × (1 − hamming/256) + 0.65 × cosine(clip)`, в процентах. `≥ 88` — та же кампания, `72–88` — вероятно та же.
3. Сходство текста: Jaccard по MinHash `≥ 0.8` — та же формулировка.
4. Найдено совпадение → добавить в группу (или создать) и опубликовать `creative.grouped.v1`. Если совпадение в канале, которого нет в `collector.channels` (по ссылке или упоминанию), — `source.discovered.v1`.

**API**: `POST /v1/search/image` (multipart), `GET /v1/search/text?q=`, `GET /v1/creative-groups/{id}`.

**Приёмка**: на синтетике пары «оригинал / обрезка / с водяным знаком / пережатие» дают ≥ 88; разные картинки < 72.

### 7.3 knowledge

**Назначение.** База знаний: правила, словари, пороги, цитаты законов. CRUD для юриста.

**Таблицы (`knowledge.*`)**

`legal_texts`: `id`, `law` (напр. «ЗРУ-776 О рекламе»), `article`, `part`, `text`, `url` (lex.uz), `edition_date`, `tsv` (tsvector для полнотекстового поиска).

`dictionaries`: `id`, `code` (напр. `gambling`, `promises`, `credit`, `supplements`, `discount`, `reklama_mark`), `title`; `dictionary_terms`: `dictionary_id`, `term`, `lang` (`uz_lat`/`uz_cyr`/`ru`), `fuzzy` (bool).

`rules`: `id`, `code`, `title`, `feature` (имя признака из 7.4), `weight` int, `params` jsonb, `legal_text_id`, `status` (`draft`/`review`/`active`/`retired`), `version` int, `valid_from`, `valid_to`, `created_by`, `approved_by`.

`rule_sets`: `version` PK, `published_at`, `thresholds` jsonb (`{"yellow":30,"red":60}`), `rules` jsonb (снимок активных правил и словарей).

**Логика**

- Правило становится `active` только после `approve` другим пользователем (в MVP — роль `admin`).
- `POST /v1/rule-sets/publish` собирает снимок всех активных правил и словарей в новую версию `rule_sets` и публикует `rules.published.v1`.
- Поиск по законам: `GET /v1/legal-texts/search?q=` — полнотекстовый поиск Postgres (`websearch_to_tsquery('simple', q)`, `ts_headline` для выделения).

**API**: CRUD `/v1/rules`, `/v1/dictionaries`, `/v1/legal-texts`; `POST /v1/rules/{id}/approve`; `POST /v1/rule-sets/publish`; `GET /v1/rule-sets/active`.

**Сиды** (`data/seeds/knowledge/`): 9 правил из 7.4, словари на трёх языках (по 15–40 терминов), 5–10 цитат статей. Тексты статей брать с lex.uz вручную, поле `url` обязательно.

**Приёмка**: публикация нового набора меняет баллы новых постов, старые сигналы остаются со своей `rule_set_version`.

### 7.4 classificator (скоринг, без LLM)

**Назначение.** Ставит каждому посту балл 0–100 и статус. Объясняет, какие признаки сработали.

**Входы.** Нормализованный текст поста + OCR-текст картинок (с bbox), ссылки, данные graph и smart_search.

**Признаки и стартовые веса**

| Код признака | Условие | Вес |
|---|---|---|
| `forbidden_topic` | Термин словаря `gambling` (и др. запрещённых) найден точно или rapidfuzz `partial_ratio ≥ 90` | +40 |
| `blocked_domain` | Конечный домен в списке заблокированных или помечен graph как зеркало | +40 |
| `similar_to_confirmed` | smart_search: сходство ≥ 88 с креативом из подтверждённого дела | +35 |
| `no_reklama_mark` | Коммерческий пост (есть ссылка, бот, промокод, цена или телефон) и `has_reklama_mark = false` | +20 |
| `promise` | Термин словаря `promises` («kafolatlangan daromad», «гарантированный доход», «100% natija», «davolaydi») | +20 |
| `shared_promo_or_bot` | Промокод или бот встречается в 3+ каналах (данные graph) | +15 |
| `obfuscation` | `flags.mixed_script` или `flags.obfuscated` | +15 |
| `credit_no_warning` | Термины `credit` есть, предупреждения о рисках нет | +15 |
| `supplement_discount` | Термины `supplements` и `discount` в одном посте | +10 |

`score = min(100, Σ weights)`; статус: `< yellow` → `green`, `< red` → `yellow`, иначе `red`. Пороги из `rule_sets.thresholds`.

**Таблицы (`classificator.*`)**

`signals`: `id`, `post_id`, `score`, `status`, `rule_set_version`, `features` jsonb — массив `{code, weight, rule_id, fragment, source: "text"|"ocr", bbox?}`, `created_at`, `recomputed_from` (id предыдущего сигнала).

`labels`: `post_id`, `label` (`violation`/`ok`), `by_user`, `at` — решения инспекторов для пересчёта весов.

**Логика**

1. На `post.captured.v1`, `creative.grouped.v1`, `cluster.updated.v1` — пересчёт сигнала поста.
2. Статус `red` → событие `ad.flagged.v1`; `yellow` и `red` попадают в очередь cases.
3. `python -m kuzatuv.classificator.recalibrate`: логистическая регрессия на `labels` (признаки — бинарные коды), новые веса = коэффициенты, приведённые к шкале 0–40; результат — черновик правил для утверждения, не автоматическая замена.

**Приёмка**: пример из плана — нет пометки (+20), `kazino` (+40), похожий креатив (+35) → 95, `red`; легальный магазин без пометки → 20, `green`; `к@зино` ловится как `forbidden_topic` + `obfuscation`.

### 7.5 graph

**Назначение.** Склеивает каналы, сайты, ботов в сети по общим уликам и находит назначение (куда ведёт реклама). Не раскрывает личность людей.

**Извлечение улик** (регулярки, из `links`, текста, OCR, лендинга):

```text
домен (после редиректов) : resolve всех href, таймаут 10 с, сохраняем цепочку
бот                      : @[A-Za-z0-9_]{3,32}bot\b  (без учёта регистра)
телефон UZ               : \+?998[\s\-]?\(?\d{2}\)?[\s\-]?\d{3}[\s\-]?\d{2}[\s\-]?\d{2}  → только hash_phone()
промокод                 : (promokod|промокод|kod|код)\s*[:\-]?\s*([A-Z0-9]{4,15})
Яндекс Метрика           : ym\((\d{5,10}),\s*['"]init  |  mc\.yandex\.ru/watch/(\d+)
Google                   : G-[A-Z0-9]{6,12} | UA-\d{4,10}-\d{1,4} | GTM-[A-Z0-9]{4,8}
Facebook Pixel           : fbq\(['"]init['"],\s*['"](\d{10,20})
```

Редиректы: сначала `httpx` с `follow_redirects`; если лендинг пустой или есть JS-редирект — запрос в `sandbox` (Playwright: открыть, ждать 10 с, вернуть финальный URL, HTML, скриншот; без загрузок и форм).

**Таблицы (`graph.*`)**

`nodes`: `id`, `type` (`channel`/`domain`/`tracker`/`promo`/`bot`/`phone_hash`/`creative_group`/`text_print`/`legal_entity`), `value`, `first_seen_at`, unique `(type, value)`.
`edges`: `id`, `src_node`, `dst_node`, `evidence` (тип улики), `weight`, `post_id`, `created_at`.
`clusters`: `id`, `confidence`, `roles` jsonb, `hypotheses` jsonb, `algo_version`, `updated_at`; `cluster_members`: `cluster_id`, `node_id`, `role`.
`requests`: `id`, `cluster_id`, `addressee` (`telegram`/`registrar`/`hosting`/`payment`), `target`, `draft_text`, `status`.
`domains`: `domain` PK, `status` (`new`/`mirror`/`requested`/`blocked`/`blocked_but_active`), `trackers` jsonb, `redirect_chain` jsonb, `screenshot_sha256`, `last_checked_at`.

**Алгоритм**

1. **Затравка**: `ad.flagged.v1` (а также каждый `post.captured.v1` — для накопления улик, без расширения).
2. **Улики** поста → узлы и рёбра `channel —evidence→ entity`.
3. **Расширение**: BFS от узлов затравки по общим уликам в своей БД. Глубина ≤ 3, узлов ≤ 500. Остановка, если на шаге нет новых сильных рёбер. Каналы из упоминаний, которых нет в collector, → `source.discovered.v1`.
4. **Склейка**: union-find по сильным уликам (`domain`, `tracker`); затем `networkx.community.louvain_communities(weight='weight', seed=42)` по всему подграфу.
5. **Уверенность** «один заказчик» для пары каналов: `P = 1 − Π(1 − wᵢ)` по группам улик; домен и его трекер — одна группа (берётся максимум).

   | Улика | w |
   |---|---|
   | общий домен | 0.7 |
   | общий трекер | 0.6 |
   | общий промокод | 0.5 |
   | общий бот | 0.5 |
   | общий хеш телефона | 0.4 |
   | тот же текст (MinHash ≥ 0.8) | 0.35 |
   | креатив ≥ 88 | 0.3 |

6. **Роли**: `publisher` — канал с постами; `destination` — домен или бот, куда ведут ссылки; `intermediary` — одинаковые креативы волнами (3+ канала за 60 мин), разные конечные бренды; `creative_origin` — канал, где креатив появился раньше всех.
7. **Первоисточник** = `destination` с максимальным PageRank (`networkx.pagerank`, вес рёбер) в кластере; при равенстве — тот, чей креатив раньше.
8. **Гипотезы** (правила, в MVP): `operator` — один домен/трекер, партнёрские параметры в URL; `intermediary` — признаки из п. 6; `coincidence` — только слабые улики. Вероятности нормировать в сумму 1.
9. **Зеркала**: домен с общим трекером с заблокированным → `domains.status = 'mirror'`.
10. **Запросы**: для каждого `destination` без установленного владельца — черновик официального запроса (шаблон в `data/seeds/requests/`).
11. События: `cluster.updated.v1`, `network.found.v1` (для кластеров, где есть красный пост), `domain.status_changed.v1`.

**Запрещено**: искать и хранить адреса, локации, ФИО, паспортные данные; «раскрывать» фейковые аккаунты; сохранять телефон в открытом виде вне сырого текста поста.

**API**: `GET /v1/clusters/{id}`, `GET /v1/clusters?min_confidence=`, `GET /v1/domains?status=`, `GET /v1/blocklist/export?format=csv|xlsx`.

**Приёмка**: на синтетике из 3 сетей (разные Метрики/промокоды) и 10 «шумовых» каналов получаются 3 кластера; пример ID Метрики + промокод + бот → 0.90; домен с трекером заблокированного помечен `mirror`.

### 7.6 cases

**Назначение.** Очередь инспектора, решение человека, пакет доказательств.

**Таблицы (`cases.*`)**

`cases`: `id`, `post_id`, `signal_id`, `cluster_id`, `status` (`new`/`in_review`/`confirmed`/`dismissed`), `assignee`, `priority` (float), `created_at`.
`decisions`: `id`, `case_id`, `decision`, `reason`, `rule_ids` jsonb, `decided_by`, `decided_at`.
`evidence`: `id`, `case_id`, `kind` (`post_html`/`image`/`landing_screenshot`/`act_pdf`/`act_json`), `sha256`, `captured_at`.

**Логика**

1. На `ad.flagged.v1` и на сигналы `yellow` — создать или обновить дело. `priority = score × ln(views + 1)`.
2. `POST /v1/cases/{id}/decision` (роль `inspector`): `confirmed` или `dismissed`, причина обязательна. Пишет строку в `classificator.labels` через `classificator.service`.
3. Пакет доказательств `GET /v1/cases/{id}/evidence.zip`: `act.json`, `act.pdf` (что, где, когда, ссылка, балл, признаки с фрагментами, **цитаты статей** из knowledge, SHA-256 всех файлов), исходные HTML и картинки.
4. События `case.confirmed.v1`, `case.dismissed.v1`, `evidence.packed.v1`.

**API**: `GET /v1/queue?status=&min_score=`, `GET /v1/cases/{id}` (карточка: пост, признаки, фрагменты, цитаты законов, похожие, кластер, домены), `POST /v1/cases/{id}/decision`, `GET /v1/cases/{id}/evidence.zip`.

**Приёмка**: без токена `inspector` решение не принимается (401/403); ZIP содержит все файлы, их хеши совпадают с записанными.

### 7.7 integrator

**Назначение.** Импорт старых данных Комитета и выгрузки.

- `POST /v1/import/channels` — CSV/XLSX со списком каналов (колонка `username` или ссылка `t.me/...`), источник `committee`.
- `POST /v1/import/blocklist` — CSV/XLSX заблокированных доменов.
- `GET /v1/export/cases?from=&to=&format=xlsx` — дела за период.
- `GET /v1/stats` — сводка по категориям: проверено постов, жёлтых, красных, подтверждено, заблокировано доменов.
- Импорт с отчётом: сколько строк принято, сколько отклонено и почему.

**Приёмка**: импорт файла с 110 каналами создаёт 110 записей; повторный импорт — 0 новых.

### 7.8 inference (CPU)

Внутренний модуль (в MVP — функции в процессе pipeline; интерфейс как у будущего сервиса):

- `ocr(image) -> list[OcrWord]` — Xattot (ONNX); если не установлен — PaddleOCR; если нет обоих — пустой список и предупреждение в лог.
- `pdq(image) -> (bits, quality)` — pdqhash.
- `clip(image) -> list[float]` — open_clip `ViT-B-32`, `laion2b_s34b_b79k`, CPU, батчи по 16.
- `minhash(text) -> bytes` — datasketch.

Каждый результат пишет имя и версию модели. Веса скачиваются один раз при сборке образа.

### 7.9 Фронтенд

- Взять `frontend/index.html` (прототип). Заменить генерацию синтетики (`makePosts()`) на `fetch` к API.
- Вкладки по сценарию демо: Очередь → Похожие → Профиль сети → Сайты → Карточка с решением.
- В карточке: фрагменты признаков подсвечены, рядом цитата статьи и ссылка на lex.uz.
- Токен — в поле настроек, хранить в памяти страницы.

---

## 8. Каталог событий

| Событие | Публикует | Слушает |
|---|---|---|
| `post.captured.v1` | collector | smart_search, classificator, graph |
| `post.edited.v1` | collector | classificator |
| `post.deleted.v1` | collector | classificator, cases |
| `source.discovered.v1` | smart_search, graph | collector |
| `creative.grouped.v1` | smart_search | classificator, graph |
| `rules.published.v1` | knowledge | classificator |
| `ad.flagged.v1` | classificator | graph, cases |
| `cluster.updated.v1` | graph | classificator |
| `network.found.v1` | graph | cases |
| `domain.status_changed.v1` | graph | classificator, integrator |
| `case.confirmed.v1`, `case.dismissed.v1` | cases | classificator, integrator |
| `evidence.packed.v1` | cases | integrator |

Пример:

```json
{
  "specversion": "1.0",
  "id": "0193a7c2-6f1e-7c4a-9b1e-2d5f0a8c3e11",
  "type": "ad.flagged.v1",
  "source": "kuzatuv/classificator",
  "subject": "post/daryo/139781",
  "time": "2026-12-03T05:31:00Z",
  "data": {"post_id": 1024, "signal_id": 88, "score": 95, "rule_set_version": 3}
}
```

---

## 9. Синтетические данные и демо

`data/synthetic/` — генератор `make_synthetic.py`:

- каналы `@syn_…`, домены в зоне `.example`, телефоны `+998 90 000-00-xx`;
- 3 сети: у каждой свой ID Метрики, промокод, бот, 2–3 варианта креатива (обрезка, водяной знак, другой фон);
- 10 шумовых каналов с обычными новостями и легальной рекламой с пометкой;
- 1 заблокированный домен и 1 его зеркало с тем же трекером;
- лендинги — статические HTML в контейнере `sandbox`.

`make demo` загружает синтетику, прогоняет конвейер и печатает ID дела с наибольшим баллом.

На демо с реальными данными показывать только публичное. Цифры Комитета — с источником, свои — с размером выборки.

---

## 10. Безопасность MVP (чек-лист)

- [ ] Все эндпоинты, кроме `/health` и `/docs`, требуют токен; решение по делу — только роль `inspector`.
- [ ] `sandbox` в отдельной docker-сети без доступа к `postgres`; без загрузок, форм, таймаут 30 с.
- [ ] Телефоны в графе — только HMAC; маска в API-ответах.
- [ ] Файлы адресуются по SHA-256; перезапись запрещена в `BlobStore`.
- [ ] Секреты только из env; `.env` в `.gitignore`.
- [ ] Логи без телефонов и токенов.
- [ ] `ruff`, `pip-audit` в `make test`.

---

## 11. Тесты и критерии приёмки MVP

- Юнит-тесты: `normalize`, регулярки улик, скоринг (примеры из 7.4), noisy-OR, сходство картинок, outbox (идемпотентность).
- Интеграционный: синтетика → `make demo` → в очереди есть дело `red` с кластером, зеркалом и цитатой закона.
- Метрика качества: 100 реальных постов, размеченных вручную **до** просмотра баллов; отчёт `precision` и `recall` для `red` и доля `yellow`. Показывать с размером выборки.

---

## 12. Открытые вопросы (к ментору)

1. Есть ли у Комитета список заблокированных сайтов для старта поиска зеркал?
2. Что хуже: пропуск или ложная тревога? От этого зависят пороги 30/60.
3. Можно ли показывать в графе маскированные телефоны?
4. В каком формате Комитет ждёт запрос на блокировку и пакет доказательств?
5. Есть ли у Комитета своя система дел (для вебхуков после MVP)?

---

## 13. Порядок работ

Приоритет: **P0** — без этого нет демо, **P1** — сильно усиливает, **P2** — если останется время.

| Этап | Что сделать | Приоритет | Готово, когда |
|---|---|---|---|
| M0 | Скелет репозитория, docker-compose, Alembic, `core/` (config, db, events/outbox, blob, security, text) | P0 | `make up`, `make test` зелёные; тест outbox проходит |
| M1 | collector: парсер `t.me/s`, сохранение, планировщик, лимиты | P0 | Фикстура Daryo парсится; 50 реальных каналов опрашиваются без дублей |
| M2 | knowledge: таблицы, сиды правил, словарей, цитат; `rule-sets/publish` | P0 | Активный набор правил отдаётся по API |
| M3 | classificator: нормализация, признаки, балл, статусы, `ad.flagged` | P0 | Примеры из 7.4 дают ожидаемые баллы |
| M4 | graph: улики, домены и редиректы (httpx), кластеры, noisy-OR, зеркала, экспорт | P0 | Синтетика даёт 3 кластера и зеркало |
| M5 | cases: очередь, карточка с цитатами, решение, ZIP | P0 | Сценарий демо проходит на синтетике |
| M6 | Фронт: подключить прототип к API | P0 | Все 4 вкладки демо работают |
| M7 | smart_search: PDQ + CLIP + MinHash, группы, `source.discovered` | P1 | Тест похожих креативов проходит |
| M8 | Песочница Playwright для JS-редиректов и скриншотов | P1 | Скриншот лендинга есть в карточке |
| M9 | OCR (Xattot) и признаки по тексту на картинке с bbox | P1 | Слово на баннере подсвечено рамкой |
| M10 | Перепроверки и удаления, пропуски в ID | P1 | Удалённый пост помечен с интервалом |
| M11 | integrator: импорт CSV/XLSX, экспорт, `/v1/stats` | P2 | Импорт 110 каналов работает |
| M12 | `recalibrate` весов по разметке | P2 | Отчёт с новыми весами-черновиками |

После code freeze (не в этом ТЗ): Keycloak и OneID, MinIO с Object Lock, RabbitMQ, вебхуки с HMAC, E-IMZO, МИП, MLflow, дообучение OCR на баннерах, Instagram (после правового решения).
