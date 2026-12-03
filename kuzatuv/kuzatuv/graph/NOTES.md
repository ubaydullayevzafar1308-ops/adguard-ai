# graph — заметки

Раздел 7.5 ТЗ (этап M4) и клиент песочницы (M8). Пути: `kuzatuv/graph/**`, `migrations/graph/**`,
`tests/graph/**`, `data/seeds/requests/**`, `data/seeds/graph/**`, `contracts/events/{cluster.updated,network.found,
domain.status_changed}.v1.json`, `changelog.d/graph.md`.

## Что сделано

| Пункт ТЗ | Где |
|---|---|
| Регулярки улик 7.5 (бот, телефон UZ → только `hash_phone`, промокод, Метрика `ym(…init`/`mc.yandex.ru/watch`, Google `G-`/`UA-`/`GTM-`, FB Pixel) из links, текста, OCR, HTML лендинга | `evidence.py`; тесты `tests/graph/test_evidence_regex.py` (`-k regex`) |
| Домен после редиректов: httpx `follow_redirects`, таймаут 10 с, цепочка сохраняется; пусто / JS-редирект / meta refresh / ошибка сети → песочница `POST {SANDBOX_URL}/render` (контракт `sandbox/README.md`), скриншот → BlobStore → `domains.screenshot_sha256` | `resolver.py`, `service._resolve_cached/_apply_resolution`; кэш ссылок `graph.link_resolutions` (24 ч) |
| SSRF-защита ссылок из постов (10-20): только http(s), без логина, без частных/служебных IP, однословных имён, `.local/.internal`, нестандартных портов; проверка каждого шага редиректа и DNS | `resolver.check_url_safe/ensure_safe`; `tests/graph/test_resolver.py` |
| Таблицы `nodes` (9 типов, CHECK, unique(type,value)), `edges` (evidence, weight, post_id, unique без дублей), `clusters`, `cluster_members`, `requests`, `domains` (+ `link_resolutions`) | `models.py`, миграция `migrations/graph/graph_0001_graph_init.py` (`alembic -x module=graph check` — без расхождений) |
| Затравка `ad.flagged.v1`; накопление улик на каждый `post.captured.v1` без расширения | `handlers.py` |
| BFS ≤ 3 шагов, ≤ 500 узлов, остановка без новых сильных рёбер; каналы из упоминаний вне collector → `source.discovered.v1` | `algo.bfs_expand`, `service._discover_sources` |
| union-find по domain/tracker (+ redirect), затем `louvain_communities(weight="weight", seed=42)` | `algo.detect_communities` |
| noisy-OR `P = 1 − Π(1 − wᵢ)` по группам улик, домен+трекер — одна группа | `algo.pair_confidence`; Метрика+промокод+бот = 0.90 |
| Роли publisher / destination / intermediary / creative_origin; первоисточник — destination с max PageRank (при равенстве — чей креатив раньше); гипотезы operator / intermediary / coincidence (сумма 1) | `algo.analyze_cluster` |
| Зеркала: общий трекер с заблокированным → `mirror` + `domain.status_changed.v1`; заблокированный отвечает → `blocked_but_active`; отправка запроса → `requested` | `service.refresh_mirrors/_apply_resolution/send_request` |
| Черновики официальных запросов для destination без владельца (бот → telegram, домен → registrar + hosting), шаблоны `data/seeds/requests/` | `service._draft_requests`, `set_destination_owner` |
| События `cluster.updated.v1` (только при изменении кластера — нет зацикливания), `network.found.v1` (кластер с красным постом), `domain.status_changed.v1`; слушает `creative.grouped.v1` (`creative_group` ≥ 0.88 / `text_print` ≥ 0.8) | `service._persist`, `handlers.py`, `contracts/events/*.json` |
| Сид `data/seeds/graph/blocked_domains.csv` | `seed.py` (`make seed`) |
| API: `GET /v1/clusters/{id}`, `GET /v1/clusters?min_confidence=`, `GET /v1/domains?status=`, `GET /v1/blocklist/export?format=csv\|xlsx`; доп.: `GET /v1/domains/{domain}`, `GET /v1/requests`, `POST /v1/requests/{id}/send` (inspector), `GET /v1/graph/posts/{id}/evidence`, `POST /v1/clusters/rebuild` (admin) | `api.py` |
| service по согласованному списку: `get_post_evidence`, `is_blocked_or_mirror`, `domain_status`, `channels_count_for_entity`, `get_cluster_for_post`, `get_cluster`, `list_clusters`, `list_domains`, `import_blocked_domains` (+ `get_cluster_domains`, `get_domain`, `export_blocklist`, `rebuild_clusters`, `list_requests`, `send_request`) | `service.py` |
| Приёмка: синтетика 3 сети + 10 шумовых → ровно 3 кластера, зеркало `luckyspin-win.example`, пары ≥ 0.90 | `tests/graph/test_synthetic.py` (полный конвейер collector → graph, песочница — эмуляция по контракту) |

## Решения и допущения

* Телефон: в `nodes.value` только HMAC (`hash_phone`), в `nodes.label` — маска (`+998 90 ***-**-12`), в API —
  маска. `SHOW_PHONE_MASK` в `service.py` — одно место, чтобы отключить показ маски (`TODO(вопрос)` 12-3).
* Популярные площадки (t.me, youtube, instagram, google, lex.uz, gov.uz …) и сокращатели ссылок — не улика
  (`evidence.COMMON_DOMAINS`, `SHORTENERS`): иначе все каналы склеились бы через youtube.com.
* Уверенность кластера — «слабое звено» максимального остовного дерева пар каналов (`TODO(вопрос)`: ТЗ задаёт
  уверенность для пары).
* «Сильное ребро» для остановки BFS — вес ≥ 0.5 (домен, трекер, промокод, бот), `TODO(вопрос)` в `algo.py`.
* Louvain вызывается с `resolution=0.5`: при 1.0 маленькая сеть «каналы — общий промокод и бот» (K_{n,2})
  разрезается пополам (одинаковая модулярность). Внутренние рёбра групп union-find сохраняются петлёй.
* Кластер — сообщество с ≥ 2 каналами-издателями; одиночный канал со своим доменом сетью не считается (шум).
* Без smart_search одинаковый файл картинки (sha256 из `collector.posts.media`) считается тем же креативом только
  для волн/creative_origin (рёбер `creative_group` graph сам не создаёт — это делает smart_search).
* Улики из HTML лендинга — трекеры (7.5-04); боты/телефоны с лендинга не извлекаются.
* OCR: `inference.service.ocr` по картинкам поста (в потоке). Отключить — `KUZATUV_GRAPH_OCR=0`.
  Кэш разрешения ссылок — `KUZATUV_GRAPH_LINK_RECHECK_HOURS` (24).
* `domain.status_changed.v1` не публикуется для нового домена со статусом `new` (иначе событие на каждый домен);
  публикуется для `null → blocked` (импорт), `new → mirror`, `blocked → blocked_but_active`, `* → requested`.
* `requested` выставляется при отправке запроса инспектором (`POST /v1/requests/{id}/send`), а не при выгрузке
  (GET без побочных эффектов); `mirror_of` сохраняется, `is_blocked_or_mirror` остаётся `True`.
* Песочница вызывается только из `resolver.py`, который исполняется только обработчиками graph (worker-pipeline);
  HTTP API graph ссылки не разрешает (5-06).
* Черновики запросов — только сведения о ресурсе (без ФИО/адресов); формат шаблонов — `TODO(вопрос)` 12-4.
* Черновики запросов (7.5 п. 10): `$addressee_title` — полное название адресата, шаблон его не дополняет тем же
  словом; `$domain_status` — статус по-русски (`DOMAIN_STATUS_TITLES`), хвост про зеркало добавляется только при
  известном `mirror_of`. Неотправленные черновики переписываются при каждом проходе кластера, если текст изменился.
  Запрос в платёжную систему — только вручную (`draft_payment_request`), реквизиты платежей не собираются.

## Нужно от других

* **smart_search**: схема `contracts/events/source.discovered.v1.json` (общая для smart_search и graph, 7.2-36) —
  graph публикует `{"username", "reason": "mention", "post_id"}`, `source="kuzatuv/graph"`. В `creative.grouped.v1`
  просьба добавить необязательное поле `kind` (`"image"` | `"text"`): при `kind="text"` graph создаёт ребро
  `text_print` (MinHash ≥ 0.8, вес 0.35), иначе `creative_group` (≥ 0.88, вес 0.3). `similarity` — 0..1
  (проценты > 1 graph тоже понимает).
* **classificator**: `graph.service.is_blocked_or_mirror(s, domain)`, `channels_count_for_entity(s, "promo"|"bot",
  value)`, `get_post_evidence(s, post_id)` (`final_domains`, `bots`, `promos`, `phone_hashes`, `trackers`).
  graph читает `classificator.service.get_latest_signal(s, post_id).status == "red"` для `network.found.v1`.
* **frontend**: на экране сети можно дать кнопку «Запрос в платёжную систему» →
  `POST /v1/clusters/{id}/requests/payment` `{"target": "домен или @бот"}` (роль inspector).
* **cases**: `graph.service.get_cluster_for_post(s, post_id)`, `get_cluster(s, id)`, `get_cluster_domains(s, id)`
  (у доменов есть `screenshot_sha256` для карточки — 13-14); слушать `network.found.v1`.
* **integrator**: `POST /v1/import/blocklist` → `graph.service.import_blocked_domains(s, rows)` (строки — `str` или
  `{domain|url, reason, blocked_at, source}`; отчёт `ImportReport`: accepted/created/updated/unchanged/rejected).
* **integration**: `CHANGELOG.md` — фрагмент `changelog.d/graph.md`. Для `make demo` со скриншотами demo должен
  выполняться в `worker-pipeline` (сеть `sandbox`), см. NOTES synthetic_sandbox.

## Зависимости

Новых нет: networkx (+ scipy для `pagerank`, уже в venv как зависимость scikit-learn/networkx), httpx, openpyxl,
respx (тесты).
