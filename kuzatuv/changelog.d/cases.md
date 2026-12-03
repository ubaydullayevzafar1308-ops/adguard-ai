## cases — очередь инспектора, карточка дела, решение, пакет доказательств (раздел 7.6)

- Таблицы `cases.cases` (одно дело на пост, `priority = score × ln(views + 1)`, + `score`, `signal_status`,
  `post_deleted_at`, `updated_at`), `decisions` (причина обязательна, `rule_ids` jsonb), `evidence`
  (kind + sha256 + имя файла в ZIP); миграция `migrations/cases/cases_0001`.
- Дела: `ad.flagged.v1` (красные) и `cases.service.upsert_from_signal` (жёлтые — вызывает classificator), идемпотентно;
  `network.found.v1`/`cluster.updated.v1` → `cluster_id`; `post.deleted.v1` → `post_deleted_at`; `seed.py` дозаполняет
  дела по уже посчитанным жёлтым/красным сигналам.
- API: `GET /v1/queue`, `GET /v1/cases/stats`, `GET /v1/cases/{id}` (карточка: пост, признаки с фрагментами и
  смещениями, цитаты законов, похожие, кластер с масками телефонов, домены, решения), `POST /v1/cases/{id}/take`,
  `POST /v1/cases/{id}/decision` (только inspector; метка в `classificator.labels`, события `case.confirmed.v1` /
  `case.dismissed.v1`), `GET /v1/cases/{id}/evidence` и `/evidence.zip` (act.json, act.pdf на DejaVuSans, исходный
  HTML, картинки, скриншоты лендингов, SHA256SUMS.txt; событие `evidence.packed.v1`), `GET /v1/blobs/{sha256}`.
- Контракты `contracts/events/case.confirmed.v1.json`, `case.dismissed.v1.json`, `evidence.packed.v1.json`.
