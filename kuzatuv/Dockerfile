# Образ приложения Kuzatuv (api, worker-collector, worker-pipeline, migrate).
#
# docker build .                         — без инференса (по умолчанию, WITH_ML=0): PDQ/CLIP/OCR недоступны,
#                                          inference деградирует (OCR → [] с предупреждением).
# docker build --build-arg WITH_ML=1 .   — CPU-инференс (7.8): torch CPU, open_clip, onnxruntime, pdqhash (extra ml)
#                                          + запасной OCR PaddleOCR (extra ocr); веса скачиваются один раз при сборке.
#   --build-arg XATTOT_MODEL_URL=... [--build-arg XATTOT_MODEL_SHA256=...] — архив ONNX-моделей Xattot
#                                          (det.onnx, rec.onnx, dict.txt); если задан, Xattot — основной OCR.
# Проверка образа без сети:
#   docker run --rm --network none <образ> python -m kuzatuv.inference.download_weights --check --skip-ocr
FROM python:3.12-slim

ARG WITH_ML=0
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH"

COPY --from=ghcr.io/astral-sh/uv:0.10.9 /uv /usr/local/bin/uv

# Рантайм-библиотеки инференса: libgl1/libglib2.0-0 — opencv (зависимость paddleocr/paddlex), libgomp1 — paddle.
RUN if [ "$WITH_ML" = "1" ]; then \
      apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 libgomp1 \
      && rm -rf /var/lib/apt/lists/*; \
    fi

WORKDIR /app

# зависимости отдельным слоем (кэш при изменении кода)
# WITH_ML=1: компилятор (build-essential: g++) нужен только на время установки — у pdqhash нет колеса для
# linux/arm64 (Docker на Apple Silicon), он собирается из исходников; после установки компилятор удаляется.
COPY pyproject.toml uv.lock README.md ./
RUN --mount=type=cache,target=/root/.cache/uv \
    set -e; \
    if [ "$WITH_ML" = "1" ]; then \
      EXTRAS="--extra ml --extra ocr"; \
      apt-get update && apt-get install -y --no-install-recommends build-essential; \
    else EXTRAS=""; fi; \
    uv sync --frozen --no-dev --no-install-project $EXTRAS; \
    if [ "$WITH_ML" = "1" ]; then \
      apt-get purge -y --auto-remove build-essential && rm -rf /var/lib/apt/lists/*; \
    fi

COPY kuzatuv ./kuzatuv
COPY migrations ./migrations
COPY alembic.ini ./
COPY contracts ./contracts
COPY scripts ./scripts
# data/ (сиды модулей, синтетика) копируется, если он есть в контексте: в чистом клоне пустые
# подкаталоги data/ могут отсутствовать, а COPY без источника роняет сборку. bind-mount учитывает .dockerignore.
RUN --mount=type=bind,source=.,target=/ctx \
    mkdir -p data/seeds data/synthetic && if [ -d /ctx/data ]; then cp -R /ctx/data/. ./data/; fi
# frontend/ (статический интерфейс, монтируется на /ui) — тоже через bind-mount: в чистом клоне его может не быть;
# скриншоты проверок в образ не попадают.
RUN --mount=type=bind,source=.,target=/ctx \
    mkdir -p frontend && if [ -d /ctx/frontend ]; then cp -R /ctx/frontend/. ./frontend/ && rm -rf ./frontend/screenshots; fi
RUN --mount=type=cache,target=/root/.cache/uv \
    if [ "$WITH_ML" = "1" ]; then EXTRAS="--extra ml --extra ocr"; else EXTRAS=""; fi; \
    uv sync --frozen --no-dev $EXTRAS

# Процесс работает под kuzatuv (домашний каталог нужен paddle для служебного кэша).
RUN useradd --system --create-home --uid 10001 kuzatuv && mkdir -p /data/blobs && chown -R kuzatuv /data

# Веса моделей скачиваются один раз при сборке (7.8) в /opt/models — общий для root и kuzatuv каталог.
# HF_HOME — CLIP (open_clip/Hugging Face), XATTOT_MODEL_DIR — ONNX-модели Xattot, PADDLE_PDX_CACHE_HOME —
# модели PaddleOCR (paddlex). KUZATUV_PADDLE_LANG=ru — модель распознавания PP-OCRv5 «eslav» (кириллица + латиница;
# в paddleocr 3.x кода языка «cyrillic» нет). Проверка источника моделей при старте отключена (рантайм без сети).
ARG XATTOT_MODEL_URL=""
ARG XATTOT_MODEL_SHA256=""
# OCR_REQUIRED=1 — сборка падает, если реальный OCR не распознал пробный баннер. По умолчанию (0) сломанный
# движок (например, нативное падение paddle) удаляется из образа и inference деградирует по 7.8 (ocr() → []).
ARG OCR_REQUIRED=0
ENV HF_HOME=/opt/models/hf \
    XATTOT_MODEL_DIR=/opt/models/xattot \
    PADDLE_PDX_CACHE_HOME=/opt/models/paddlex \
    PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK=True \
    KUZATUV_PADDLE_LANG=ru
# Один RUN: загрузка, проверка без сети и права в одном слое (chmod в отдельном слое продублировал бы веса).
# Сборка падает, если CLIP/PDQ не работают без сети; OCR проверяется реальным распознаванием баннера
# (scripts/check_inference.py, в отдельном процессе — переживает segfault движка).
RUN set -e; mkdir -p /opt/models; \
    if [ "$WITH_ML" = "1" ]; then \
      python -m kuzatuv.inference.download_weights; \
      HF_HUB_OFFLINE=1 python -m kuzatuv.inference.download_weights --check --skip-ocr; \
      if [ "$OCR_REQUIRED" = "1" ]; then OCR_MODE=--require-ocr; else OCR_MODE=--drop-broken-ocr; fi; \
      HF_HUB_OFFLINE=1 python scripts/check_inference.py $OCR_MODE; \
    fi; \
    chmod -R a+rX /opt/models; \
    for d in locks temp func_ret; do mkdir -p /opt/models/paddlex/$d && chmod 1777 /opt/models/paddlex/$d; done
# Рантайм без сети: веса берутся только из кэша.
ENV HF_HUB_OFFLINE=1

USER kuzatuv

EXPOSE 8000
CMD ["uvicorn", "kuzatuv.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
