# smart_search — заметки модуля

Этап M7, раздел 7.2 ТЗ. События раздела 8: публикует `creative.grouped.v1`, `source.discovered.v1`;
слушает `post.captured.v1`, а также `case.confirmed.v1` / `case.dismissed.v1` (креативы подтверждённых дел).
Сам не краулит: нет HTTP-клиентов; посты — `collector.service`, картинки — BlobStore, модели — `inference.service`.

## Устройство

| Файл | Что внутри |
|---|---|
| `models.py` | таблицы схемы `smart_search` (ниже); `PdqBits` — `bit(256)` ⇄ строка '0'/'1' (asyncpg `BitString`) |
| `similarity.py` | формула 7.2 (`combine`, `image_similarity`, `hamming` по спискам вариантов), пороги 88/72/0.8, `image_level`, LSH-корзины MinHash |
| `service.py` | публичные функции (ниже), индексация поста, поиск кандидатов, группы, `source.discovered` |
| `handlers.py` | `post.captured.v1` → `index_post`; `case.confirmed.v1`/`case.dismissed.v1` → `record_case_decision` |
| `api.py` | `POST /v1/search/image`, `GET /v1/search/text`, `GET /v1/search/similar/{post_id}`, `GET /v1/creative-groups`, `GET /v1/creative-groups/{id}` |
| `schemas.py` | DTO; поддерживают и атрибуты, и `obj["post_id"]` / `obj.get(...)` |

### Таблицы

| Таблица | По ТЗ | Сверх ТЗ |
|---|---|---|
| `image_index` | `media_sha256` PK, `post_id` (первый пост с картинкой), `pdq bit(256)`, `pdq_quality int`, `clip vector(512)` | индекс HNSW (`vector_cosine_ops`), `pdq_variants bit(256)[]`, `ocr_text`, `models` jsonb (имя+версия pdq/clip/ocr), `created_at` |
| `text_index` | `post_id` PK, `minhash bytea`, `text_norm` | `lsh_bands bigint[]` + GIN, `words`, `model`, `created_at`, `updated_at` |
| `creative_groups` | `id`, `created_at` | `updated_at` |
| `creative_group_members` | `group_id`, `post_id`, `similarity` | `kind` (`image`/`text`), `matched_post_id`, `added_at`; PK `(group_id, post_id)`, unique `post_id` (пост — в одной группе) |
| `image_posts` | — | картинка ↔ посты (одна и та же картинка в нескольких каналах кампании хранится в `image_index` один раз) |
| `matches` | — | пары похожих постов (картинка ≥ 72 %, текст Jaccard ≥ 0.8) в обе стороны, `level` `same`/`probable` |
| `case_decisions` | — | последнее решение по делу из событий cases (`confirmed`/`dismissed`, позднее не перетирается ранним) |
| `discovered_sources` | — | каналы, о которых уже опубликован `source.discovered.v1` (одно событие на канал) |

### Логика `post.captured.v1` (`service.index_post`)

1. Пост из `collector.service.get_post` (заглушки пропусков и ненайденные — пропуск). Картинки `post.media` (sha256)
   → байты из BlobStore. Уже известная картинка не пересчитывается (только строка в `image_posts`).
2. Новые картинки (в потоке): `inference.service.pdq_variants` (элемент 0 = `pdq()` → `pdq`, остальные →
   `pdq_variants`), `clip_batch` (батч на пост), `ocr` → `ocr_text`.
3. Текст: `normalize(mask_phones_in_text(text_raw + " " + OCR-текст)).clean` → `inference.service.minhash`
   (128 перестановок, шинглы по 3 слова) → `text_index` (upsert). Телефоны маскируются до нормализации — в индексе
   их нет в открытом виде.
4. Кандидаты по картинкам: тот же файл в других постах (100 %) + pgvector `ORDER BY clip <=> :v LIMIT 50`
   (`SET LOCAL hnsw.ef_search = 100`), затем точная формула `0.35 × (1 − hamming/256) + 0.65 × cosine` в процентах.
   `hamming` — минимум по парам PDQ-вариантов обеих картинок (см. «Решения»). ≥ 72 → `matches`.
5. Кандидаты по тексту: общие LSH-корзины (32 полосы × 4; GIN `&&`), затем `inference.service.jaccard` ≥ 0.8.
   Тексты короче `MIN_TEXT_WORDS = 6` слов не склеиваются.
6. «Та же кампания» (картинка ≥ 88 или текст ≥ 0.8) → пост и совпавшие посты в группу: нет групп — новая;
   одна — добавить; несколько — слить в старейшую. `creative.grouped.v1` — по одному на каждого нового или
   перенесённого участника (`similarity` в событии — доля 0..1). Вероятные совпадения (72–88) в группу не попадают,
   но видны в `similar_posts` с `level="probable"`.
7. Для постов, только что попавших в группу: каналы из ссылок `t.me/<канал>`, упоминаний `@канал` и упоминаний,
   найденных collector'ом (`mentions`, в т.ч. «переслано из»), которых нет в `collector.channels`
   (`collector.service.get_channel_by_username`) → `source.discovered.v1` с `reason="creative"` и доп. полями
   `via` (`link`/`mention`/`forward`), `group_id`. Боты (`…bot`), служебные пути t.me и сам канал пропускаются.

Идемпотентность: upsert по естественным ключам (`media_sha256`, `(post_id, media_sha256)`, `post_id`,
`(post_id, other_post_id, kind)`), unique `post_id` в группах, `discovered_sources` — повтор события/вызова не создаёт
строк и событий (тесты `test_index_post_idempotent`, `test_post_captured_via_outbox_idempotent`).

## Публичные функции service (для соседей; session первым аргументом)

| Функция | Результат |
|---|---|
| `max_similarity_to_confirmed(s, post_id)` | `float \| None` — **проценты 0..100**, max сходства картинок поста с картинками постов подтверждённых дел (сам пост исключён); `None` — нет картинок или нет подтверждённых дел. Для `similar_to_confirmed` сравнивать с `service.IMAGE_SAME_THRESHOLD` (88) |
| `similar_posts(s, post_id, limit=20)` | `list[SimilarPost]`: `post_id`, `similarity` (%; текст — Jaccard × 100), `kind` (`image`/`text`), `level` (`same`/`probable`), `level_label`, `kinds`, `image_similarity`, `text_jaccard`, `group_id`, `channel_id`, `username`, `permalink`, `published_at`; доступ и `item.post_id`, и `item["post_id"]` |
| `get_group_for_post(s, post_id)` / `get_creative_group(s, group_id)` | `CreativeGroupOut \| None`: `id`, `size`, `channels_count`, `channels`, `members[{post_id, similarity, kind, matched_post_id, username, permalink, …}]` |
| `list_creative_groups(s, min_size=2, limit=100, offset=0)` | `list[CreativeGroupSummary]` |
| `similar_posts_out(s, post_id, limit)` | `SimilarPostsOut` (то же + группа самого поста) |
| `search_image(s, data, limit=20, min_similarity=72)` / `search_text(s, q, limit=20)` | поиск (как в API) |
| `index_post(s, post_id)` | `IndexReport` — индексация поста (то же, что обработчик; можно звать из `make demo`) |
| `record_case_decision(s, case_id, post_id, status, signal_id=None, decided_at=None)`, `confirmed_post_ids(s)` | решения по делам |
| `image_similarity`, `image_level`, `IMAGE_SAME_THRESHOLD`, `IMAGE_PROBABLE_THRESHOLD`, `TEXT_SAME_THRESHOLD` | правила 7.2 |

## Решения и допущения

- **Устойчивость к обрезке.** Одиночный PDQ на обрезке 4 % даёт hamming 40–100 → сходство 84–86 (< 88).
  Поэтому храню PDQ обрезанных вариантов (`inference.service.pdq_variants`, совет inference) и считаю hamming как
  минимум по парам вариантов. Формула ТЗ и колонка `pdq bit(256)` (= PDQ полной картинки) не меняются.
- Реальные числа (ViT-B-32 laion2b_s34b_b79k + pdqhash, `tests/smart_search/test_ml_acceptance.py`):
  синтетика `data/synthetic/out` — обрезка 93.1–96.2, водяной знак 92.9–95.5, пережатие 94.3–98.0, другой фон
  98.6–98.7; разные креативы и шум 39.5–53.6. Картинки Pillow из теста: обрезка/водяной знак/пережатие ≥ 88,
  «документ» против баннера < 72. Замечание: два абстрактных баннера одного генератора (градиент + фигуры +
  надпись) CLIP считает похожими (~75, «вероятно та же») — поэтому в «разных» Pillow-тест берёт картинку другого
  типа.
- Шкала `similarity`: везде в API/service — проценты 0..100; в `creative.grouped.v1` — доля 0..1 (§4.3).
- Нет CLIP (не установлен extra `ml`) — картинки поста не индексируются (ERROR в лог, `images_failed`), текст
  индексируется и склеивается; ошибка OCR — пустой OCR-текст + WARNING. Битая/недоступная картинка — пропуск.
- `source.discovered.v1` публикуется только для постов, попавших в группу (ТЗ: «если совпадение в канале, которого
  нет в collector»), один раз на канал.
- `POST /v1/search/image`: до 10 МБ (413), тип не-изображение — 415, не открывается Pillow — 422; имя файла клиента
  не используется, файл не сохраняется.
- `GET /v1/search/text`: Jaccard по MinHash (LSH-кандидаты) + вхождение нормализованного запроса в `text_norm`
  (короткие запросы MinHash почти не находит). Фрагмент `snippet` — из нормализованного текста с масками телефонов.
- `# TODO(вопрос)`: `MIN_TEXT_WORDS = 6` подобран вручную — проверить на реальных постах.
- `# TODO(вопрос)`: `max_similarity_to_confirmed` учитывает только картинки («креатив»); совпадение текста с
  подтверждённым делом сюда не входит (его можно получить из `similar_posts` + `confirmed_post_ids`).
- `post.edited.v1` не слушаю (по каталогу раздела 8 его слушает только classificator) — после правки текста
  `text_index` не обновляется до повторного `post.captured.v1`.

## Нужно от других

- **core**: в `EVENT_SUBSCRIBERS` (`kuzatuv/core/events.py`) добавить `smart_search` слушателем
  `case.confirmed.v1` и `case.dismissed.v1` (подписка есть в `handlers.py`, нужна для `max_similarity_to_confirmed`;
  тест подписок сейчас проверяет только пары из каталога). При желании — строка в таблице §8/§4.3 CONVENTIONS.
- **integration**: применить миграцию `smart_search_0001` к общей БД (`make migrate`) и пересобрать образы
  `api`/`worker-pipeline` (новый роутер и обработчики). `worker-pipeline` должен видеть тот же `BLOB_DIR`, что
  `worker-collector` (картинки постов), и иметь extra `ml` + веса CLIP (`WITH_ML=1`), иначе картинки не индексируются.
  В `make demo` можно не делать ничего особого: индексация идёт обработчиком `post.captured.v1`.
- **classificator**: `similar_to_confirmed` = `await smart_search.service.max_similarity_to_confirmed(s, post_id)`
  `>= smart_search.service.IMAGE_SAME_THRESHOLD` (проценты). После `case.confirmed.v1` порядок обработчиков в одной
  пачке не гарантирован — если пересчёт сигналов идёт на `case.confirmed.v1`, smart_search может ещё не записать
  решение; надёжнее пересчитывать на `creative.grouped.v1` / по запросу.
- **cases / frontend**: «похожие» в карточке — `smart_search.service.similar_posts(s, post_id)` или
  `GET /v1/search/similar/{post_id}`; кампания — `GET /v1/creative-groups/{id}` (`channels_count`, `channels`).
- **graph**: `creative.grouped.v1` даёт `group_id`, `post_id`, `similarity` (0..1), `kind`, `matched_post_id`; для
  ребра «тот же текст (MinHash ≥ 0.8)» смотрите `kind == "text"`, для «креатив ≥ 88» — `kind == "image"`.
  Контракт `contracts/events/source.discovered.v1.json` общий: graph кладёт `reason` из enum
  (`mention`/`link`/`forward`/`graph`), доп. поля `via`/`group_id` — только у smart_search.

## Зависимости

Новых нет: pgvector, SQLAlchemy, Pillow (проверка загружаемой картинки), python-multipart (FastAPI `UploadFile`) —
уже в venv/`pyproject.toml`. Модели и MinHash — только через `inference.service` (pdqhash/open_clip/datasketch
напрямую не импортируются).
