# inference — заметки

## Сделано (7.8, порты 6.3; части M7 и M9)

| Пункт | Где |
|---|---|
| `ocr(image) -> list[OcrWord]` (слово, уверенность, bbox) | `service.ocr`, `ocr.py` |
| OCR: Xattot (ONNX, onnxruntime, CPU) — основной | `ocr.XattotOnnxOCR` |
| OCR: нет Xattot → PaddleOCR (API 2.x `ocr()` и 3.x `predict()`) | `ocr.PaddleOCRBackend`, `ocr.select_ocr_backend` |
| OCR: нет обоих → `[]` + WARNING в лог | `ocr.NullOCR` |
| PaddleOCR 3.x: рамки слов в пикселях исходной картинки (`use_doc_orientation_classify=False`, `use_doc_unwarping=False` — без UVDoc) | `ocr._paddle_attempts`; `tests/inference/test_ocr_banner_real.py` (IoU ≥ 0.5 для KAZINO, BONUS, 200%) |
| PaddleOCR: `cpu_threads = min(ядер, 8)`, env `KUZATUV_OCR_THREADS`, не больше `OMP_NUM_THREADS` (иначе SIGSEGV в Docker linux/arm64) | `ocr.paddle_cpu_threads` |
| PaddleOCR: язык по умолчанию `ru` (есть в 2.x и 3.x); `cyrillic` в 3.x → `ru`; причина отказа движка — с текстом исключения | `ocr.DEFAULT_PADDLE_LANG`, `ocr.select_ocr_backend` |
| `pdq(image) -> (bits, quality)` — pdqhash, 256 бит | `service.pdq`, `hashing.pdq` |
| `clip(image)` — open_clip `ViT-B-32` / `laion2b_s34b_b79k`, `device="cpu"`, L2-норма, 512 | `service.clip`, `clip.ClipEmbedder` |
| `clip_batch(list)` — батчи по 16 | `service.clip_batch`, `clip.CLIP_BATCH_SIZE` |
| `minhash(text) -> bytes` — datasketch, 128 перестановок, шинглы по 3 слова; `jaccard(a, b)` | `hashing.py` |
| `image_similarity` = `0.35×(1−hamming/256)+0.65×cosine`, % ; пороги 88/72; текст ≥ 0.8 | `similarity.py` |
| Каждый результат несёт имя и версию модели (`.model`, `.version`) + `model_info()` | `schemas.py`, `service.model_info` |
| Ленивое кэширование моделей в процессе (потокобезопасно) | `clip.get_embedder`, `ocr.get_ocr` |
| Реализации портов `OCR`, `ImageEmbedder`, `Hasher` | `get_ocr()`, `get_embedder()`, `get_hasher()` |
| Скачивание весов один раз (сборка образа) | `download_weights.py` (+ `warmup.py` — алиас для текущего Dockerfile) |

Тесты: `tests/inference/` — быстрые без весов (MinHash/Jaccard, формула, деградация OCR, адаптеры Xattot и
PaddleOCR на подменённых движках, граница модуля) и `ml` (реальные PDQ/CLIP, приёмка 7.2 на Pillow-картинках
и на `data/synthetic/out/images`).

## Решения

- **Устойчивость к обрезке.** PDQ очень чувствителен к обрезке: сдвиг кадра на 2–5 % даёт hamming 40–100 из 256,
  и с одиночным PDQ пара «оригинал / обрезка» на синтетике даёт 84–86 (< 88). Поэтому есть `pdq_variants(image)`:
  PDQ полной картинки (элемент 0 == `pdq()`) + 18 обрезанных вариантов (2–12 % со всех сторон, 5/10/15 % с одной).
  `hamming`/`image_similarity` принимают и одиночные хеши, и **списки** вариантов — тогда hamming = минимум по
  парам (расстояние между наилучшим образом совмещёнными кадрами). Формула 7.2 не меняется. 19 хешей ≈ 50 мс.
- **CLIP без центральной обрезки**: `image_resize_mode="squash"` (картинка целиком сжимается до 224×224) —
  на широких баннерах центральная обрезка open_clip теряет края; cosine «оригинал/обрезка» выше на 0.05–0.1.
- Фактические числа (`image_similarity` со списками вариантов):
  - Pillow-баннеры из тестов: обрезка 5 % / 10 % снизу / 8 % справа / водяной знак / JPEG q40+60 % —
    89.6…96.9; разные картинки — 29.5…55.1.
  - `data/synthetic/out/images`: original vs crop/watermark/recompress/bg — 91.7…98.7; разные креативы и шум —
    ≤ 60.1. С одиночным PDQ обрезка даёт 83.9–85.9 — поэтому нужны варианты (см. «Нужно от других»).
- MinHash: `datasketch.MinHash(num_perm=128, seed=1, scheme="affine32")`, сериализация — 128 × little-endian
  uint32 = 512 байт. Слова — `[^\W_]+('...)?` в нижнем регистре; нормализацию (`core.text.normalize`) делает
  вызывающий. Текст из < 3 слов — один шингл; пустой текст ни на что не похож (`jaccard = 0.0`).
- OCR WARNING пишется один раз на процесс (дальше DEBUG), чтобы не засорять лог на каждой картинке.
- Xattot: на PyPI пакета нет (404). Адаптер ожидает ONNX-экспорт в формате PP-OCR: `det.onnx` (DB, выход
  `[1,1,H,W]`), `rec.onnx` (CTC, `[1,T,C]`), `dict.txt`, необязательный `xattot.json`; рамки слов — по шагам CTC.
  `# TODO(вопрос)`: уточнить формат реальных моделей Xattot и откуда их брать (URL для `XATTOT_MODEL_URL`).
- Результаты — подклассы простых типов: `PdqResult` распаковывается как `(bits, quality)`, `Embedding` — это
  `list[float]` (пишется в `vector(512)`), `MinHashBytes` — `bytes` (в `bytea`), `OcrWordResult` — `OcrWord`.
- Функции синхронные (CONVENTIONS §3.1). Из async-кода: `await asyncio.to_thread(service.clip, data)`.

### Переменные окружения

| Переменная | По умолчанию | Назначение |
|---|---|---|
| `KUZATUV_OCR_BACKEND` | `auto` | `auto` \| `xattot` \| `paddle` \| `none` |
| `XATTOT_MODEL_DIR` | `/opt/models/xattot` | каталог моделей Xattot |
| `XATTOT_MODEL_URL`, `XATTOT_MODEL_SHA256` | — | архив моделей для `download_weights` (сборка) |
| `KUZATUV_PADDLE_LANG` | `ru` | язык PaddleOCR: `ru` — в 3.x PP-OCRv5 «eslav» (кириллица + латиница), в 2.x — модель cyrillic; старое значение `cyrillic` в 3.x автоматически заменяется на `ru` |
| `KUZATUV_OCR_THREADS` | `min(ядер, 8)` | потоки CPU PaddleOCR (`cpu_threads`); больше числа ядер не берётся; если задан `OMP_NUM_THREADS` — не больше него |
| `PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK` | `True` (ставится через `setdefault` перед `import paddleocr`) | без сетевой проверки хостингов моделей paddlex |
| `KUZATUV_CLIP_CACHE_DIR` | — (кэш HF) | каталог весов open_clip |
| `HF_HOME`, `HF_HUB_OFFLINE` | — | кэш Hugging Face; `1` — рантайм без сети |

## Нужно от других

- **integration (после 7.8-17/18/19)**:
  1. Пересобрать образ `WITH_ML=1`. Проверено без пересборки: в `kuzatuv-k-ml:latest` (linux/arm64, 8 ядер,
     `--network none`) с подмонтированными новым `kuzatuv/inference` и пакетом `paddleocr 3.7.0`
     `python scripts/check_inference.py --require-ocr` → «OCR работает: paddleocr 3.7.0: KAZINO BONUS 200%», exit 0;
     рамки KAZINO (46,198,469,295), BONUS (63,392,256,450), 200% (294,392,449,450); `cpu_threads=8`.
     Причина segfault именно в `check_inference.py`: родитель (`check_core_models` → `available()`) импортирует
     paddle, тот выставляет `OMP_NUM_THREADS=1`, дочерний процесс-проба его наследует, а `cpu_threads > OMP_NUM_THREADS`
     → SIGSEGV (проверено: `OMP_NUM_THREADS=4` + 8 потоков → 139; 4 + 4 → 0; без OMP 10 потоков на 8 ядрах → 139).
     Теперь `paddle_cpu_threads()` ограничивает потоки и ядрами, и `OMP_NUM_THREADS`.
  2. Модели UVDoc и PP-LCNet_x1_0_doc_ori больше не используются — их можно не скачивать при сборке.
  3. `.env.example`: можно добавить необязательную `KUZATUV_OCR_THREADS` (см. таблицу); `KUZATUV_PADDLE_LANG=ru`
     в Dockerfile/Makefile теперь совпадает с умолчанием и не обязателен.
  4. Проверку IoU ≥ 0.5 для BONUS/200% Fable просил в `tests/quality/test_ocr_banner.py` (файл integration — не
     правлю): она есть в `tests/inference/test_ocr_banner_real.py`; при желании продублировать в quality.

- **integration (Dockerfile)**: при `WITH_ML=1` веса уже скачиваются строкой
  `python -m kuzatuv.inference.warmup` (алиас `download_weights`). Добавить до неё:
  `ENV HF_HOME=/opt/models/hf XATTOT_MODEL_DIR=/opt/models/xattot`, опционально
  `ARG XATTOT_MODEL_URL` / `ARG XATTOT_MODEL_SHA256` (передать в env шага загрузки);
  после неё: `RUN chmod -R a+rX /opt/models` (процесс работает под `kuzatuv`) и `ENV HF_HUB_OFFLINE=1`
  (контейнер работает без сети; проверка: `python -m kuzatuv.inference.download_weights --check --skip-ocr`).
  Каноническое имя скрипта — `download_weights` (можно заменить `warmup` на него).
- **integration (.env.example)**: необязательные `KUZATUV_OCR_BACKEND`, `XATTOT_MODEL_DIR`, `KUZATUV_PADDLE_LANG`,
  `KUZATUV_CLIP_CACHE_DIR` (см. таблицу выше).
- **smart_search**: для приёмки «оригинал / обрезка ≥ 88» сравнивать **списки** `service.pdq_variants(img)`, а не
  одиночный `pdq()`: в `image_index.pdq` хранить `variants[0].bits` (как в ТЗ), а варианты — дополнительно
  (например, колонка `pdq_variants bit(256)[]`), и передавать списки в `service.image_similarity(...)`.
  Кандидатов удобно отбирать по CLIP (pgvector, cosine), затем досчитывать формулу. MinHash —
  `service.minhash(normalize(text).clean + " " + service.ocr_text(words))`, порог — `service.is_same_text(j)`,
  для LSH — `service.minhash_to_datasketch(b)`. Имя/версию модели брать из `.model`/`.version` результатов.
- **classificator / graph (M9)**: `service.ocr(image)` → слова с `bbox` (x0, y0, x1, y1) в пикселях исходной
  картинки и `confidence`; признак из OCR — `source="ocr"`, `bbox=word.bbox`.

## Зависимости

- Установлен extra `ml` (`uv pip install --python .venv/bin/python -e '.[ml]'`): torch 2.15.0, torchvision 0.29.2,
  open_clip_torch 4.2.2, onnxruntime 1.32.0, pdqhash 0.2.9 — все уже в `pyproject.toml`. Веса CLIP скачаны в
  локальный кэш HF (`python -m kuzatuv.inference.download_weights`).
- `scipy` (транзитивная зависимость scikit-learn из раздела 3) — `ndimage.label` в постобработке детектора Xattot.
- PaddleOCR не установлен (тянет paddlepaddle ~1 ГБ; запасной движок из раздела 3): включить —
  `uv pip install paddleocr paddlepaddle`; без него и без моделей Xattot `ocr()` возвращает `[]` с WARNING.
