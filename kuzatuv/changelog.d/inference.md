## M7/M9 — inference

- `kuzatuv/inference/service.py`: `ocr`, `pdq`, `pdq_variants`, `clip`, `clip_batch` (по 16), `minhash`, `jaccard`,
  `image_similarity` (0.35 × PDQ + 0.65 × CLIP, %), пороги 88/72 и 0.8, `model_info`; у каждого результата
  есть имя и версия модели.
- OCR: Xattot (ONNX, onnxruntime, CPU) → PaddleOCR → пустой список с WARNING; реализации портов `OCR`,
  `ImageEmbedder`, `Hasher`; ленивая загрузка моделей.
- CLIP: open_clip ViT-B-32 / laion2b_s34b_b79k, CPU, L2-нормированный вектор 512 (resize «squash»).
- PDQ-варианты (обрезки 2–15 %) для сравнения «оригинал / обрезка»: на синтетике ≥ 91.7 при ≥ 88 по ТЗ.
- `python -m kuzatuv.inference.download_weights` — скачивание весов один раз при сборке образа (`--check` — без сети).
- `tests/inference/`: 78 тестов (быстрые + `ml` с реальными PDQ/CLIP).
- PaddleOCR 3.x: без UVDoc/классификатора ориентации документа — рамки слов в пикселях исходной картинки
  (на баннере синтетики IoU ≥ 0.5 для KAZINO, BONUS, 200%); `cpu_threads = min(ядер, 8)` (env `KUZATUV_OCR_THREADS`,
  не больше `OMP_NUM_THREADS`) — OCR больше не падает с SIGSEGV в Docker linux/arm64; язык по умолчанию `ru`
  (`cyrillic` в 3.x → `ru`); в причине отказа OCR-движка — текст исключения.
