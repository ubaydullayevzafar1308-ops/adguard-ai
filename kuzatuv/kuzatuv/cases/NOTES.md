# cases — заметки

## Сделано (раздел 7.6 ТЗ)

- `models.py` + `migrations/cases/cases_0001_cases_init.py` (ветка `cases`, `depends_on=core_0001`; autogenerate по
  модулю пустой): `cases` (unique `post_id`), `decisions`, `evidence` (unique `(case_id, kind, sha256)`).
- `service.py`: `upsert_from_signal(s, signal)` (жёлтые/красные; старый сигнал не перетирает новый; решённое дело
  статус не меняет), `upsert_from_flag`, `set_cluster`, `mark_post_deleted`, `backfill_from_signals`, `get_case`,
  `get_case_by_post`, `get_case_card`, `list_queue(s, status=None, min_score=None, limit, offset, signal_status)`,
  `list_cases_between(s, from_, to)` (по `created_at`), `list_decisions`, `list_evidence`, `stats`, `take_case`,
  `decide(s, case_id, decision, reason, decided_by, rule_ids)`.
- `evidence.py`: ZIP-пакет и PDF (reportlab, шрифт `kuzatuv/cases/fonts/DejaVuSans*.ttf`, лицензия DejaVu — свободная).
- `handlers.py`: `ad.flagged.v1`, `network.found.v1`, `cluster.updated.v1`, `post.deleted.v1`.
- `api.py`: `/v1/queue`, `/v1/cases/stats`, `/v1/cases/{id}`, `/v1/cases/{id}/take`, `/v1/cases/{id}/decision`,
  `/v1/cases/{id}/evidence`, `/v1/cases/{id}/evidence.zip`, `/v1/blobs/{sha256}`.

## Решения и ограничения

- Жёлтые сигналы: события нет; classificator вызывает `cases.service.upsert_from_signal` (его NOTES).
- `GET /v1/queue` без `status` — все дела; `status=open` — `new`+`in_review`; можно список через запятую.
- `start`/`end` признака: смещения из `matches` classificator, если согласованы с текстом, иначе поиск фрагмента
  без учёта регистра; для фрагментов с замаскированным телефоном — `null`.
- `/v1/blobs/{sha}` требует токен (общий `require_auth`): фронт берёт файл через `fetch` с заголовком и
  `URL.createObjectURL`. HTML отдаётся с `Content-Security-Policy: sandbox`.
- `case.*.v1`: `signal_id = 0`, если сигнала у дела нет (на практике дело всегда создаётся по сигналу).

## Нужно от других

- Ничего обязательного. После применения миграции на стенде: `python -m kuzatuv.seed cases` — создать дела для
  уже посчитанных жёлтых/красных сигналов.
