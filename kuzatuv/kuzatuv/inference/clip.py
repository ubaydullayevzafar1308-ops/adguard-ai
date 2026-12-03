"""CLIP-эмбеддинги картинок: open_clip ``ViT-B-32`` / ``laion2b_s34b_b79k``, CPU, батчи по 16 (7.8).

Модель загружается лениво один раз на процесс (``ClipEmbedder.load``). Веса скачиваются заранее
(``python -m kuzatuv.inference.download_weights`` при сборке образа); в рантайме сеть не нужна, если задан
``HF_HUB_OFFLINE=1`` и кэш (``HF_HOME`` или ``KUZATUV_CLIP_CACHE_DIR``) содержит веса.
"""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Sequence
from typing import Any

import numpy as np
from PIL import Image

from ._common import load_image, package_version
from .schemas import Embedding, ModelInfo

log = logging.getLogger(__name__)

__all__ = [
    "CLIP_ARCH",
    "CLIP_BATCH_SIZE",
    "CLIP_DEVICE",
    "CLIP_DIM",
    "CLIP_PRETRAINED",
    "CLIP_RESIZE_MODE",
    "ClipEmbedder",
    "clip_available",
    "clip_model_info",
    "get_embedder",
]

CLIP_ARCH = "ViT-B-32"
CLIP_PRETRAINED = "laion2b_s34b_b79k"
CLIP_DEVICE = "cpu"
CLIP_DIM = 512
CLIP_BATCH_SIZE = 16
#: Картинка целиком сжимается до 224×224 (без центральной обрезки open_clip по умолчанию): рекламные баннеры
#: часто широкие, и центральная обрезка теряет края, а обрезанный вариант креатива даёт заметно другой вектор
#: (на синтетике cosine «оригинал/обрезка 9 %» 0.81–0.91 при ``shortest`` против 0.90–0.96 при ``squash``).
CLIP_RESIZE_MODE = "squash"


def clip_available() -> bool:
    try:
        import open_clip  # noqa: F401
        import torch  # noqa: F401
    except ImportError:
        return False
    return True


def clip_model_info() -> ModelInfo:
    return ModelInfo(
        name=f"open_clip/{CLIP_ARCH}",
        version=f"{CLIP_PRETRAINED}@open_clip_torch-{package_version('open_clip_torch')}",
        extra={
            "device": CLIP_DEVICE,
            "dim": str(CLIP_DIM),
            "resize": CLIP_RESIZE_MODE,
            "torch": package_version("torch"),
        },
    )


def clip_cache_dir() -> str | None:
    """Каталог кэша весов open_clip (``KUZATUV_CLIP_CACHE_DIR``); ``None`` — стандартный кэш Hugging Face."""
    return os.environ.get("KUZATUV_CLIP_CACHE_DIR") or None


class ClipEmbedder:
    """Реализация порта ``core.ports.ImageEmbedder`` на open_clip (CPU)."""

    def __init__(self, cache_dir: str | None = None, batch_size: int = CLIP_BATCH_SIZE) -> None:
        self.cache_dir = cache_dir
        self.batch_size = batch_size
        self._lock = threading.Lock()
        self._model: Any = None
        self._preprocess: Any = None

    # ------------------------------------------------------------ загрузка
    @property
    def loaded(self) -> bool:
        return self._model is not None

    def load(self) -> None:
        """Загрузить модель (один раз). Нет torch/open_clip → ``RuntimeError``."""
        if self._model is not None:
            return
        with self._lock:
            if self._model is not None:
                return
            try:
                import open_clip
                import torch  # noqa: F401  (нужен open_clip; проверяем наличие явно)
            except ImportError as exc:
                raise RuntimeError("CLIP недоступен: не установлены torch/open_clip_torch (extra ml)") from exc
            log.info("Загрузка CLIP %s/%s на %s", CLIP_ARCH, CLIP_PRETRAINED, CLIP_DEVICE)
            model, _, preprocess = open_clip.create_model_and_transforms(
                CLIP_ARCH,
                pretrained=CLIP_PRETRAINED,
                device=CLIP_DEVICE,
                cache_dir=self.cache_dir,
                image_resize_mode=CLIP_RESIZE_MODE,
            )
            model.eval()
            self._preprocess = preprocess
            self._model = model

    # ------------------------------------------------------------ инференс
    def embed(self, image: bytes) -> list[float]:
        return self.embed_batch([image])[0]

    def embed_batch(self, images: Sequence[bytes | Image.Image]) -> list[Embedding]:
        """Эмбеддинги списка картинок, по ``batch_size`` (16) за проход модели; порядок сохраняется."""
        if not images:
            return []
        pil_images = [load_image(img) for img in images]  # ValueError на битой картинке — до загрузки модели
        self.load()
        import torch

        info = clip_model_info()
        out: list[Embedding] = []
        for start in range(0, len(pil_images), self.batch_size):
            chunk = pil_images[start : start + self.batch_size]
            batch = torch.stack([self._preprocess(img) for img in chunk]).to(CLIP_DEVICE)
            with torch.no_grad():
                features = self._model.encode_image(batch).float()
            vectors = _l2_normalize(features.cpu().numpy())
            out.extend(Embedding(vec.tolist(), model=info.name, version=info.version) for vec in vectors)
        return out


def _l2_normalize(matrix: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return matrix / norms


_EMBEDDER: ClipEmbedder | None = None
_EMBEDDER_LOCK = threading.Lock()


def get_embedder() -> ClipEmbedder:
    """Общий для процесса экземпляр ``ClipEmbedder`` (модель грузится при первом вызове ``embed``)."""
    global _EMBEDDER
    if _EMBEDDER is None:
        with _EMBEDDER_LOCK:
            if _EMBEDDER is None:
                _EMBEDDER = ClipEmbedder(cache_dir=clip_cache_dir())
    return _EMBEDDER


def reset_embedder() -> None:
    """Сбросить кэш модели (для тестов)."""
    global _EMBEDDER
    with _EMBEDDER_LOCK:
        _EMBEDDER = None
