## M4 — graph: улики, домены и редиректы, кластеры, noisy-OR, зеркала, экспорт (+ клиент песочницы M8)

- Таблицы `graph.nodes` (9 типов из 7.5, CHECK, unique `(type, value)`), `edges` (тип улики, вес, `post_id`,
  уникальность без дублей), `clusters`, `cluster_members`, `requests`, `domains`, кэш `link_resolutions`
  (миграция `migrations/graph/graph_0001`).
- `kuzatuv/graph/evidence.py`: регулярки 7.5 — бот, телефон UZ (только `hash_phone`, маска для экрана), промокод,
  Яндекс Метрика, Google `G-`/`UA-`/`GTM-`, Facebook Pixel — из links, текста, OCR и HTML лендинга.
- `kuzatuv/graph/resolver.py`: httpx `follow_redirects`, таймаут 10 с, цепочка редиректов; пустой лендинг,
  JS-редирект, meta refresh или ошибка сети → песочница `POST {SANDBOX_URL}/render`, скриншот → BlobStore →
  `domains.screenshot_sha256`; SSRF-защита (внутренние адреса, каждый шаг редиректа, DNS).
- `kuzatuv/graph/algo.py`: BFS (≤ 3 шага, ≤ 500 узлов, остановка без новых сильных рёбер), union-find по
  domain/tracker + `louvain_communities(weight="weight", seed=42)`, noisy-OR по группам улик (домен+трекер — одна
  группа; Метрика+промокод+бот = 0.90), роли, первоисточник по PageRank, гипотезы operator/intermediary/coincidence.
- Обработчики: `post.captured.v1` (накопление улик), `ad.flagged.v1` (расширение и кластеризация),
  `creative.grouped.v1` (`creative_group`/`text_print`). События `cluster.updated.v1` (только при изменении),
  `network.found.v1` (кластер с красным постом), `domain.status_changed.v1`, `source.discovered.v1`.
- Зеркала по общему трекеру с заблокированным, `blocked_but_active`, `requested` при отправке запроса; черновики
  официальных запросов по шаблонам `data/seeds/requests/` (telegram/registrar/hosting/payment).
- API: `GET /v1/clusters`, `GET /v1/clusters/{id}`, `GET /v1/domains`, `GET /v1/blocklist/export?format=csv|xlsx`,
  `GET /v1/requests`, `POST /v1/requests/{id}/send`, `GET /v1/graph/posts/{id}/evidence`, `POST /v1/clusters/rebuild`.
- Сид `data/seeds/graph/blocked_domains.csv` (`make seed`). Приёмка на синтетике: ровно 3 кластера, зеркало,
  пары ≥ 0.90 (`tests/graph/test_synthetic.py`).
- Черновики официальных запросов: исправлено «Регистратор домена домена …»; статус домена — по-русски (новый /
  зеркало / запрошена блокировка / заблокирован / заблокирован, но отвечает), упоминание «зеркало заблокированного
  домена …» — только у зеркал; черновики (ещё не отправленные) обновляются при смене статуса домена-цели.
- Черновик запроса в платёжную систему (`payment.md`) создаёт инспектор: `graph.service.draft_payment_request`,
  `POST /v1/clusters/{id}/requests/payment` (inspector).
