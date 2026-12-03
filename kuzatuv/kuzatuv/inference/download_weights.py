"""Скачать веса моделей один раз (при сборке образа, 7.8): ``python -m kuzatuv.inference.download_weights``.

* CLIP ``ViT-B-32`` / ``laion2b_s34b_b79k`` — в кэш Hugging Face (``HF_HOME``) или ``KUZATUV_CLIP_CACHE_DIR``;
  после загрузки модель прогоняется на тестовой картинке (512 чисел, норма 1).
* Xattot (ONNX) — если задан ``XATTOT_MODEL_URL`` (архив .tar.gz/.zip с ``det.onnx``, ``rec.onnx``, ``dict.txt``),
  архив скачивается, сверяется с ``XATTOT_MODEL_SHA256`` (если задан) и распаковывается в ``XATTOT_MODEL_DIR``.
* PaddleOCR — если пакет установлен, его модели скачиваются при первой инициализации.

В рантайме сеть не нужна: задайте ``HF_HUB_OFFLINE=1`` (``--check`` проверяет именно это — загрузку без сети).
Код возврата: 0 — успех, 1 — не удалось получить обязательные веса CLIP.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import logging
import os
import sys
import tarfile
import zipfile
from pathlib import Path

from PIL import Image

log = logging.getLogger("kuzatuv.inference.download_weights")


def _probe_image() -> bytes:
    img = Image.new("RGB", (64, 48), (200, 30, 60))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def download_clip() -> None:
    from .clip import CLIP_DIM, ClipEmbedder, clip_cache_dir, clip_model_info

    embedder = ClipEmbedder(cache_dir=clip_cache_dir())
    embedder.load()
    vec = embedder.embed(_probe_image())
    norm = sum(v * v for v in vec) ** 0.5
    if len(vec) != CLIP_DIM or abs(norm - 1.0) > 1e-3:
        raise RuntimeError(f"CLIP вернул вектор длины {len(vec)} с нормой {norm:.4f}")
    info = clip_model_info()
    log.info("CLIP готов: %s %s", info.name, info.version)


def _safe_extract_zip(data: bytes, target: Path) -> None:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        root = target.resolve()
        for member in zf.namelist():
            dest = (target / member).resolve()
            if not dest.is_relative_to(root):
                raise RuntimeError(f"Небезопасный путь в архиве: {member}")
        zf.extractall(target)


def download_xattot(url: str, target: Path, sha256: str | None) -> None:
    import httpx

    from .ocr import XATTOT_FILES, xattot_files_present

    if xattot_files_present(target):
        log.info("Модели Xattot уже есть в %s", target)
        return
    log.info("Скачивание моделей Xattot в %s", target)
    with httpx.Client(follow_redirects=True, timeout=300) as client:
        resp = client.get(url)
        resp.raise_for_status()
        data = resp.content
    digest = hashlib.sha256(data).hexdigest()
    if sha256 and digest.lower() != sha256.lower():
        raise RuntimeError(f"SHA-256 архива Xattot не совпал: {digest}")
    target.mkdir(parents=True, exist_ok=True)
    if url.endswith(".zip") or data[:2] == b"PK":
        _safe_extract_zip(data, target)
    else:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as tf:
            tf.extractall(target, filter="data")
    # архив мог содержать один вложенный каталог — поднимем файлы на уровень target
    if not xattot_files_present(target):
        for sub in target.iterdir():
            if sub.is_dir() and xattot_files_present(sub):
                for item in sub.iterdir():
                    item.rename(target / item.name)
                break
    if not xattot_files_present(target):
        raise RuntimeError(f"В архиве Xattot нет файлов {', '.join(XATTOT_FILES)}")
    log.info("Модели Xattot распакованы (sha256 архива %s)", digest)


def download_paddle() -> None:
    import importlib.util

    if importlib.util.find_spec("paddleocr") is None:
        log.info("PaddleOCR не установлен — пропуск")
        return
    from .ocr import PaddleOCRBackend

    PaddleOCRBackend()
    log.info("Модели PaddleOCR загружены")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Скачать веса моделей inference один раз")
    parser.add_argument("--skip-clip", action="store_true", help="не скачивать CLIP")
    parser.add_argument("--skip-ocr", action="store_true", help="не скачивать модели OCR")
    parser.add_argument("--check", action="store_true", help="проверить, что CLIP загружается без сети")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    if args.check:
        os.environ["HF_HUB_OFFLINE"] = "1"
    status = 0
    if not args.skip_clip:
        try:
            download_clip()
        except Exception as exc:
            log.error("Не удалось получить веса CLIP: %s", exc)
            status = 1
    if not args.skip_ocr and not args.check:
        url = os.environ.get("XATTOT_MODEL_URL")
        if url:
            from .ocr import xattot_model_dir

            try:
                download_xattot(url, xattot_model_dir(), os.environ.get("XATTOT_MODEL_SHA256"))
            except Exception as exc:  # OCR необязателен: без моделей ocr() вернёт [] с предупреждением
                log.warning("Модели Xattot не скачаны: %s", exc)
        else:
            log.info("XATTOT_MODEL_URL не задан — модели Xattot не скачиваются")
        try:
            download_paddle()
        except Exception as exc:
            log.warning("Модели PaddleOCR не скачаны: %s", exc)
    return status


if __name__ == "__main__":
    sys.exit(main())
