"""Общие утилиты inference: чтение картинок, версии пакетов, ленивый кэш моделей в процессе."""

from __future__ import annotations

import io
import threading
from collections.abc import Callable
from importlib import metadata

from PIL import Image, ImageOps, UnidentifiedImageError

#: Ограничение размера декодируемой картинки (защита от «бомб» распаковки): 50 Мп.
MAX_IMAGE_PIXELS = 50_000_000


def load_image(image: bytes | Image.Image) -> Image.Image:
    """Байты картинки (JPEG/PNG/WebP/…) или PIL.Image → RGB-изображение с учётом EXIF-поворота.

    Ошибка формата → ``ValueError`` с русским текстом.
    """
    if isinstance(image, Image.Image):
        img = image
    else:
        if not image:
            raise ValueError("Пустое изображение")
        try:
            img = Image.open(io.BytesIO(image))
            if img.width * img.height > MAX_IMAGE_PIXELS:
                raise ValueError("Изображение слишком большое")
            img.load()
        except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
            raise ValueError("Не удалось прочитать изображение") from exc
    try:
        img = ImageOps.exif_transpose(img)
    except Exception:  # pragma: no cover - битый EXIF не должен ронять инференс
        pass
    if img.mode != "RGB":
        if img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info):
            rgba = img.convert("RGBA")
            background = Image.new("RGB", rgba.size, (255, 255, 255))
            background.paste(rgba, mask=rgba.getchannel("A"))
            img = background
        else:
            img = img.convert("RGB")
    return img


def package_version(dist: str) -> str:
    """Версия установленного пакета или ``"не установлен"``."""
    try:
        return metadata.version(dist)
    except metadata.PackageNotFoundError:
        return "не установлен"


class LazyModel[T]:
    """Ленивая потокобезопасная загрузка тяжёлого объекта один раз на процесс."""

    def __init__(self, factory: Callable[[], T]) -> None:
        self._factory = factory
        self._lock = threading.Lock()
        self._value: T | None = None
        self._loaded = False

    def get(self) -> T:
        if not self._loaded:
            with self._lock:
                if not self._loaded:
                    self._value = self._factory()
                    self._loaded = True
        return self._value  # type: ignore[return-value]

    @property
    def loaded(self) -> bool:
        return self._loaded

    def reset(self) -> None:
        with self._lock:
            self._value = None
            self._loaded = False
