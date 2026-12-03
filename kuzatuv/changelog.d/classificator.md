## M3 — classificator: скоринг без LLM (раздел 7.4)

- Схема `classificator`: `signals` (балл 0–100, статус только green/yellow/red, `rule_set_version`, `features`
  `{code, weight, rule_id, fragment, source: text|ocr, bbox?}`, `recomputed_from`), `labels` (violation/ok),
  `ocr_cache`. Миграция `classificator_0001`.
- 9 признаков таблицы 7.4 по `core.text.normalize` + rapidfuzz `partial_ratio ≥ 90`; веса, пороги и параметры —
  только из активного `rule_set` knowledge; `score = min(100, Σ)`.
- Пересчёт на `post.captured/edited/deleted`, `creative.grouped`, `cluster.updated`, `domain.status_changed`,
  `rules.published`, `case.confirmed/dismissed`; сигналы неизменяемы, без дублей при повторной доставке;
  `red` → `ad.flagged.v1` только при изменении балла/статуса. Контракт `contracts/events/ad.flagged.v1.json`.
- API: `GET /v1/signals/{post_id}` (+ history, by-id, список, stats), `POST /v1/signals/{post_id}/recompute`,
  `GET/POST /v1/labels`. Приёмка: 95/red, 20/green, `к@зино` → forbidden_topic + obfuscation; новый набор правил
  меняет баллы, старые сигналы сохраняют версию.

## M9 — classificator: признаки по тексту на картинке

- OCR картинок поста (`inference.service.ocr`, кэш по SHA-256); признак по слову на баннере — `source: "ocr"`,
  `bbox` в пикселях картинки, `media_sha256`. Проверено на синтетическом баннере с настоящим PaddleOCR.

## M12 — classificator: пересчёт весов по разметке

- `python -m kuzatuv.classificator.recalibrate`: логистическая регрессия (scikit-learn) по меткам инспекторов на
  бинарных кодах признаков, коэффициенты → шкала 0–40, черновики правил в knowledge (не автозамена), отчёт.

## Скоринг: правила по реальным каналам (декабрь 2026)

- `forbidden_topic`: новые бренды букмекеров в словаре; незнакомый букмекер («fairpari») — только рядом с призывом
  (промокод, бонус, скачать, регистрация); новости о блокировках и арестах без призыва не считаются рекламой;
  «ставка» как оклад или процент не считается азартными играми.
- `promises`: раздачи «за приглашённых» и «чудо-похудение».
- `obfuscation` учитывается только вместе с другим риском. Это отступление от таблицы 7.4: отдельно признак давал
  21 ложную тревогу из 234 на незнакомых каналах, вместе с другими — 3.
- На 49 незнакомых каналах: найдено 38 нарушений из 61 (было 22), ложных тревог 3 из 234 (было 25).

## Рассрочка «без процентов» (3 декабря 2026)

- Новый признак `zero_installment` (+60, красный): слова о рассрочке рядом с «без процентов», «foizsiz», «0% ustama». Статьи о скрытых наценках не считаются рекламой.
- `GET /v1/queue/clean` — свежие посты без нарушений для раздела «В порядке».
