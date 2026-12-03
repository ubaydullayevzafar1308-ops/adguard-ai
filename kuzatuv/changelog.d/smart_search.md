## M7 — smart_search: PDQ + CLIP + MinHash, группы креативов, `source.discovered`

- Таблицы `smart_search.*` (миграция `migrations/smart_search/smart_search_0001`, ветка `smart_search`):
  `image_index` (`media_sha256` PK, `post_id`, `pdq bit(256)`, `pdq_quality`, `clip vector(512)` + индекс HNSW
  `vector_cosine_ops`, сверх ТЗ — `pdq_variants bit(256)[]`, `ocr_text`, `models`), `text_index` (`post_id` PK,
  `minhash bytea`, `text_norm`, сверх ТЗ — `lsh_bands bigint[]` + GIN, `words`, `model`), `creative_groups`,
  `creative_group_members` (`group_id`, `post_id`, `similarity`), служебные `image_posts`, `matches`,
  `case_decisions`, `discovered_sources`.
- Обработчик `post.captured.v1`: PDQ (+ обрезанные варианты), CLIP и OCR каждой картинки через
  `inference.service`; MinHash (128 перестановок, шинглы по 3 слова) нормализованного текста + OCR-текста;
  кандидаты — pgvector по CLIP (top-50), затем формула `0.35×(1−hamming/256)+0.65×cosine` в %; ≥ 88 — та же
  кампания, 72–88 — «вероятно та же»; текст — LSH-корзины + Jaccard ≥ 0.8. Совпадение → группа (создать / добавить /
  слить) + `creative.grouped.v1`; каналы из ссылок/упоминаний постов группы, которых нет в collector →
  `source.discovered.v1` (`reason="creative"`). Идемпотентно (upsert, inbox, однократное событие на канал).
- Подписка на `case.confirmed.v1` / `case.dismissed.v1` → `max_similarity_to_confirmed` для `similar_to_confirmed`.
- API: `POST /v1/search/image` (multipart), `GET /v1/search/text?q=`, `GET /v1/search/similar/{post_id}`,
  `GET /v1/creative-groups`, `GET /v1/creative-groups/{id}`.
- `service`: `max_similarity_to_confirmed`, `similar_posts`, `get_group_for_post`, `get_creative_group`,
  `list_creative_groups`, `search_image`, `search_text`, `index_post`, `record_case_decision`.
- Контракты `contracts/events/creative.grouped.v1.json`, `contracts/events/source.discovered.v1.json`.
- Тесты `tests/smart_search/` (82): формула и пороги, MinHash/LSH, индексация, группы, слияние, идемпотентность,
  `source.discovered`, решения по делам, API, сквозной прогон синтетики; `ml` — приёмка 7.2 на реальных моделях
  (синтетика: «та же» 92.9–98.7, разные 39.5–53.6; картинки Pillow: обрезка/водяной знак/пережатие ≥ 88).
