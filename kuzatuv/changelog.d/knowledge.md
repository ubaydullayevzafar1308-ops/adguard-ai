## M2 — knowledge (раздел 7.3)

- Схема `knowledge`: `legal_texts` (генерируемый `tsv` + GIN, url на lex.uz обязателен), `dictionaries`,
  `dictionary_terms` (uz_lat/uz_cyr/ru, fuzzy), `rules` (draft/review/active/retired, версии, valid_from/to,
  created_by/approved_by), `rule_sets` (неизменяемые снимки правил и словарей, пороги). Миграция `knowledge_0001`.
- Правило становится active только через `POST /v1/rules/{id}/approve` (admin, approved_by ≠ created_by);
  правка активного правила создаёт новую версию.
- `POST /v1/rule-sets/publish` (admin): снимок активных правил и словарей, пороги из env SCORE_YELLOW/SCORE_RED
  по умолчанию, событие `rules.published.v1`; `GET /v1/rule-sets/active`, `/v1/rule-sets`, `/v1/rule-sets/{v}`.
- CRUD `/v1/rules`, `/v1/dictionaries` (+ термины), `/v1/legal-texts`; поиск
  `GET /v1/legal-texts/search?q=` (`websearch_to_tsquery('simple')` + `ts_headline`).
- Сиды: 9 правил таблицы 7.4 со ссылками на статьи, 7 словарей на трёх языках, 9 цитат ЗРУ-776 (lex.uz);
  `python -m kuzatuv.seed knowledge` публикует rule_set v1. Контракт `contracts/events/rules.published.v1.json`.
- Словарь `gambling`: одиночные `tikish`/`тикиш` (многозначно: «ставить»/«шить») заменены словосочетаниями
  `pul tikish`, `stavka tikish`, `garov tikish` (и кириллица). Сид удаляет термины из `retired_terms` в уже
  загруженной БД и переопубликует rule_set (с порогами действующего), если изменил словари.

## Загрузка законов из PDF

- `POST /v1/legal-texts/import` и экран «База знаний»: PDF разбирается на статьи, повторная загрузка не создаёт дублей, устаревшие цитаты в правилах отмечаются.
- Цитаты ЗРУ-776 (ст. 16, 43, 46, 47) заменены дословным текстом lex.uz.
- Новая зависимость `pypdf` (нет в разделе 3 ТЗ): чтение текста PDF.

## Документы из любых источников и проверенные организации

- База знаний больше не привязана к lex.uz: ссылка на источник необязательна, есть список загруженных документов.
- Списки проверенных организаций (`/v1/org-groups`) и признак `not_in_registry` (+60): реклама темы без организации из списка.
- Первый список: лицензия на Умру, 15 названий, сверен с реестром Комитета по делам религий.
