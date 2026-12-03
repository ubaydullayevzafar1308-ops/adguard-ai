# Синтетические данные Kuzatuv (раздел 9 ТЗ)

Генератор: `make_synthetic.py` (владелец — synthetic_sandbox). Детерминированный: фиксированный `seed`
(по умолчанию `20261203`), без системного времени и `Image.effect_noise`; два запуска дают побайтно одинаковые
файлы (проверяется `tests/synthetic`).

```bash
.venv/bin/python data/synthetic/make_synthetic.py           # перегенерировать out/ и sandbox/landings/
.venv/bin/python data/synthetic/make_synthetic.py --check   # сохранённые файлы == генерации (exit 1, если нет)
.venv/bin/python data/synthetic/make_synthetic.py --seed 7 --out /tmp/syn/out --landings /tmp/syn/landings
```

Результат хранится в репозитории (нужен образам `api` и `sandbox` без запуска генератора). После правки
генератора — перегенерировать и закоммитить `data/synthetic/out/` и `sandbox/landings/`.

## Что внутри

| Сущность | Значение |
|---|---|
| Каналы | 20, все `@syn_…`: 10 каналов трёх сетей + 10 шумовых |
| Домены | только зона `.example` |
| Телефоны | только `+998 90 000-00-xx` (вымышленные) |
| Сеть A «LuckySpin» (азартные игры, `operator`) | Метрика `96170431`, промокод `LUCKY777`, бот `@syn_luckyspin_bot`, лендинг `luckyspin-win.example` (зеркало заблокированного `luckyspin.example`); каналы `syn_kino_tv`, `syn_futbol_live`, `syn_qiziqarli`; 3 волны |
| Сеть B «FastProfit» (обещания дохода, `operator`) | Метрика `97340218`, промокод `PROFIT30`, бот `@syn_profit_bot`; посты ведут на `go.fastprofit.example` — **JS-редирект** на `fastprofit.example/start/`; каналы `syn_biznes_xabar`, `syn_kripto_uz`, `syn_pul_topish`; 3 волны; текст: обещание дохода + онлайн-кредит без предупреждения о рисках, слово `kredit` замаскировано кириллической «е» → **70 (red) без данных соседей** |
| Сеть C «NaturaHub» (БАДы, `intermediary`) | Метрика `95512076`, промокод `NATURA50`, бот `@syn_natura_bot`, общий домен посредника `adhub.example/go/<бренд>/` (meta refresh) → **разные конечные бренды** `slimfit/vitamax/nutriplus/greenleaf.example`; в каждой волне **один и тот же креатив** в 4 каналах за ≤ 60 мин; 2 волны; текст: БАД + скидка + «to'liq davolaydi» (замаскировано кириллической «а») → **65 (red) без данных соседей** |
| Креативы (Pillow) | по сети: `original`, `crop` (4% слева/справа), `watermark`, `other_background`, `recompress` (75%, JPEG q=35) |
| Шум | 10 каналов: 3 новости (узб. латиница/кириллица, русский) + легальная реклама с `#reklama`; у каждого свой домен, телефон и GA — шум не склеивается |
| Блокировка | 1 заблокированный домен `luckyspin.example` (`out/blocklist.csv`) и 1 зеркало `luckyspin-win.example` с тем же трекером (Метрика `96170431`) |
| Лендинги | статические HTML со счётчиками Метрики (`ym(ID, "init"`, `mc.yandex.ru/watch/ID`), GA (`G-…`, `GTM-…`), FB Pixel (`fbq('init', '…')`) — в `sandbox/landings/<домен>/…`, отдаются песочницей |
| Служебные страницы песочницы | `selftest.example/{autosubmit,download,hang,popup}/` — проверка запрета форм/загрузок, таймаута, всплывающих окон |

### Сценарии (ключи `manifest.scenarios`)

| Ключ | Пост | Ожидание |
|---|---|---|
| `tz74_a` | `syn_qiziqarli`: «Yangi kazino ochildi! … 500 000 so'm … Tel», креатив A `watermark`, без пометки | после подтверждения дела по посту `A-w1-syn_kino_tv` (креатив A `original`): `no_reklama_mark` + `forbidden_topic` + `similar_to_confirmed` = **95, red** |
| `tz74_b` | `syn_moda_uz`: легальный магазин, цена + ссылка `modashop.example`, без пометки | **20, green** (`no_reklama_mark`) |
| `tz74_c` | `syn_futbol_live`: «Лучшее онлайн к@зино!…» | `forbidden_topic` + `obfuscation` |
| `ocr_banner` | `syn_kino_tv`: текст без запрещённых слов, картинка-баннер «KAZINO / BONUS 200%» | `forbidden_topic` только по OCR (M9) |
| `promise` | `B-w1-syn_biznes_xabar` | `promise` («kafolatlangan daromad», «гарантированный доход») |
| `supplement_discount` | `C-w1-syn_salomatlik` | `supplement_discount` (vitamin/BAD + chegirma/скидка) |
| `legal_ad_marked` | первая легальная реклама шума | пометка есть, `green` |

Сеть B упоминает канал `@syn_profit_signals`, которого нет среди каналов (`manifest.discoverable_channels`) —
для `source.discovered.v1`.

Измеренное сходство (формула 7.2: PDQ + CLIP ViT-B-32 laion2b_s34b_b79k): пары «оригинал / вариант» 91.9–98.7,
разные креативы 35–49 (`tests/synthetic/test_similarity_ml.py`, маркер `ml`). Обрезка сильнее ~4% по краям
роняет PDQ-часть и даёт < 88.

## Формат `out/`

```text
out/
  manifest.json      # ожидания для интеграционных тестов (ниже)
  pages/<username>.html  # страница t.me/s/<username> (до 20 постов, старые → новые)
  images/*.jpg       # креативы, баннер OCR, картинки шума
  blocklist.csv      # domain,reason,blocked_at,source — импорт заблокированных доменов
  channels.csv       # username (https://t.me/…),title,subscribers,kind — импорт каналов
```

**Страницы t.me/s** повторяют разметку настоящей ленты: `.tgme_channel_info_header_title`,
`.tgme_channel_info_header_username`, `.tgme_channel_info_counter .counter_value` (подписчики),
`.tgme_widget_message[data-post="<username>/<id>"]`, `.tgme_widget_message_text` (ссылки `<a href>`,
`@упоминания` → `https://t.me/<name>`, `#хештеги` → `?q=%23…`, переносы `<br/>`),
`.tgme_widget_message_views`, `time[datetime]` (UTC), `.tgme_widget_message_photo_wrap` со
`style="background-image:url('data:image/jpeg;base64,…')"` — картинка встроена в страницу, поэтому
`collector.service.ingest_page_html` работает без сети (sha256 картинки = `manifest.images[*].sha256`).

**manifest.json** (основные поля):

| Поле | Что |
|---|---|
| `seed`, `generator_version`, `base_time`, `counts` | параметры генерации |
| `channels[]` | `username, title, subscribers, kind (network/noise), network, page, message_ids` |
| `networks[]` | `code, name, theme, expected_role, trackers{metrika,ga,gtm,fb_pixel}, promo, bot, phone, landing_domain, domains, channels, brands, creative_images, ad_post_keys, waves[{wave, first, last, span_minutes, channels}]` |
| `expected_clusters[]`, `expected_cluster_count` (= 3) | каналы/домены/трекер/промокод/бот каждого ожидаемого кластера, `min_pair_confidence` 0.9 (Метрика + промокод + бот); затравка 7.5 п. 1: `seed_status` = red, `seed_min_score` = 60, `seed_post_keys`, `seed_standalone_score` (A 60, B 70, C 65), `seed_features` — сигнал рекламы сети по сидам 7.4 без `shared_promo_or_bot`/`blocked_domain`/`similar_to_confirmed`, поэтому `ad.flagged.v1` публикуется в каждой сети |
| `noise_channels[]` | 10 шумовых каналов (не входят ни в один кластер) |
| `blocked_domains[]`, `mirrors[]` | `{domain, reason, blocked_at, source}`, `{domain, mirror_of, shared_tracker}` |
| `js_redirect` | `{from, to}` |
| `landings[]` | `url, domain, path, file (относительно sandbox/landings), network, status (active/blocked/mirror), trackers, js_redirect_to, meta_refresh_to` |
| `images{}` | `имя → {sha256, content_type, creative, variant, ocr_text?}` |
| `creative_pairs` | `same` (должны давать ≥ 88), `different` (< 72) |
| `scenarios{}` | см. таблицу выше |
| `posts[]` | `key, username, message_id, permalink, published_at, kind, network, wave, brand, text, image, links, views, phones, has_reklama_mark, expected` (у рекламы сетей: `status` red, `min_score`, `standalone_score`, `features`) |

## Загрузка (`make demo`)

`kuzatuv/demo.py` вызывает `async def load(session) -> dict` из этого файла:

1. `graph.service.import_blocked_domains(session, rows)` — строки `blocklist.csv` (если graph готов);
2. для каждого канала `collector.service.add_channel(session, username, "seed", "hot", title=…, subscribers=…)`;
3. `collector.service.ingest_page_html(session, username, html, fetched_at)` — collector сохраняет посты,
   картинки (BlobStore) и публикует `post.captured.v1`; дальше работает настоящий конвейер.

Транзакцией владеет вызывающий. Повторная загрузка дублей не создаёт.
