# crawler

Поиск финансовой рекламы (кредиты, займы, рассрочка) в Telegram-каналах и на сайтах Узбекистана.
Все скрипты пишут в одну SQLite-базу `data/crawl.db`. Команды запускать из корня репозитория.

| файл | что делает |
|---|---|
| `tg_snowball.py` | обходит Telegram-каналы через `t.me/s/<name>`, находит новые каналы по пересылкам, @упоминаниям и ссылкам (до глубины 3). Сиды — `crawler/seeds.txt` |
| `site_crawler.py` | обходит сайты из `crawler/seeds_sites.txt` и таблицы `domains`: robots.txt, 1 запрос в 3 с на домен, до 10 доменов параллельно, глубина 2, до 30 страниц на домен. Детектор смотрит только основной текст страницы (trafilatura), без меню и подвала |
| `ct_watch.py` | ищет новые сайты в журналах сертификатов crt.sh по словам kredit, qarz, zaym, nasiya, mikroqarz, credit, loan; оставляет только `.uz` и домены с qarz/nasiya/mikroqarz |
| `report.py` | собирает HTML-отчёт: статистика, каналы, домены, последние 50 реклам |
| `detector.py` | общий детектор рекламы и фильтр доменов: соцсети, госсайты (gov.uz и *.gov.uz, lex.uz, cbu.uz, mf.uz, stat.uz, president.uz), Википедия и новостные сайты сидов (kun.uz, daryo.uz, gazeta.uz) не попадают в `domains` и не обходятся |

Домены, найденные в рекламных постах (`telegram`), на сайтах (`site`) и в сертификатах (`ct`), попадают
в таблицу `domains`. `site_crawler.py` подхватывает их сам.

## TODO

- Сайты на JavaScript (agrobank.uz, asakabank.uz, aloqabank.uz) отдают пустой HTML, и краулер их не читает.
  План: если основной текст после httpx короче 200 символов, открывать страницу через Playwright
  (chromium headless, свой User-Agent без подделки, таймаут 30 с, не больше 2 вкладок одновременно).
  Если и браузер получает 403, помечать домен `status=blocked` и больше не трогать.

## Установка с нуля

```sh
python3 -m venv crawler/.venv
crawler/.venv/bin/pip install -r crawler/requirements.txt
crawler/.venv/bin/python crawler/tg_snowball.py --max-channels 200
```

## Команды

```sh
# Telegram
crawler/.venv/bin/python crawler/tg_snowball.py --max-channels 200   # обойти до 200 каналов и выйти
crawler/.venv/bin/python crawler/tg_snowball.py --loop               # работать постоянно
crawler/.venv/bin/python crawler/tg_snowball.py --export data/ads.csv   # реклама из Telegram в CSV

# Сайты
crawler/.venv/bin/python crawler/site_crawler.py --max-pages 300     # сделать до 300 запросов и выйти
crawler/.venv/bin/python crawler/site_crawler.py --loop              # работать постоянно
crawler/.venv/bin/python crawler/site_crawler.py --export data/site_ads.csv

# Сертификаты (crt.sh медленный: один проход — от 5 до 25 минут)
crawler/.venv/bin/python crawler/ct_watch.py                         # один проход
crawler/.venv/bin/python crawler/ct_watch.py --loop                  # раз в час

# Отчёт и тесты
crawler/.venv/bin/python crawler/report.py --out data/report.html && open data/report.html
crawler/.venv/bin/python crawler/test_tg_snowball.py
```

В режиме `--loop` скрипт не завершается: спит до следующего обхода и продолжает. Ctrl+C — аккуратный выход
со статистикой. Флаги `--max-channels` и `--max-pages` действуют только без `--loop`.

## На ночь

Три процесса в фоне. `caffeinate -is` не даёт Mac уснуть, пока процесс жив (`-s` работает только от сети,
крышку не закрывать). `nohup` — чтобы процессы пережили закрытие терминала. Логи — в `data/`.

```sh
mkdir -p data
nohup caffeinate -is crawler/.venv/bin/python -u crawler/tg_snowball.py --loop  >> data/tg.log   2>&1 &
nohup caffeinate -is crawler/.venv/bin/python -u crawler/site_crawler.py --loop >> data/site.log 2>&1 &
nohup caffeinate -is crawler/.venv/bin/python -u crawler/ct_watch.py --loop     >> data/ct.log   2>&1 &
```

Смотреть, как идёт: `tail -f data/tg.log data/site.log data/ct.log`

Утром — остановить (каждый скрипт допишет в лог итоговую статистику) и собрать отчёт:

```sh
pkill -INT -f 'crawler/(tg_snowball|site_crawler|ct_watch)\.py'
crawler/.venv/bin/python crawler/report.py --out data/report.html && open data/report.html
```
