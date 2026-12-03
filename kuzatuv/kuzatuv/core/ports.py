"""Порты (интерфейсы) общих зависимостей — раздел 6.3 ТЗ.

Модули зависят от этих протоколов, а не от конкретных реализаций:
``LocalBlobStore`` (core.blob), OCR/эмбеддер/хешер (модуль inference).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable


@dataclass(frozen=True, slots=True)
class OcrWord:
    """Слово, найденное OCR: текст, уверенность 0..1, рамка (x0, y0, x1, y1) в пикселях исходной картинки."""

    text: str
    confidence: float
    bbox: tuple[int, int, int, int]


@dataclass(frozen=True, slots=True)
class ModelInfo:
    """Имя и версия модели — пишутся рядом с каждым результатом инференса (7.8)."""

    name: str
    version: str
    extra: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class PdqHash:
    """PDQ-хеш: 256 бит строкой из '0'/'1' (для bit(256) в Postgres) и качество 0..100."""

    bits: str
    quality: int

    def __post_init__(self) -> None:
        if len(self.bits) != 256 or set(self.bits) - {"0", "1"}:
            raise ValueError("PDQ-хеш должен быть строкой из 256 символов '0'/'1'")


@dataclass(frozen=True, slots=True)
class BlobMeta:
    sha256: str
    size: int
    content_type: str


@runtime_checkable
class BlobStore(Protocol):
    async def put(self, data: bytes, content_type: str) -> str:
        """Сохранить байты; вернуть sha256 (hex). Путь = sha256. Повторный put того же содержимого не пишет файл."""
        ...

    async def get(self, sha256: str) -> bytes:
        """Прочитать байты по sha256. Нет файла — ``BlobNotFoundError``."""
        ...

    async def exists(self, sha256: str) -> bool: ...

    async def meta(self, sha256: str) -> BlobMeta: ...


@runtime_checkable
class OCR(Protocol):
    def read(self, image: bytes) -> list[OcrWord]:  # слово, уверенность, bbox
        ...


@runtime_checkable
class ImageEmbedder(Protocol):
    def embed(self, image: bytes) -> list[float]:  # 512 чисел (open_clip ViT-B-32)
        ...


@runtime_checkable
class Hasher(Protocol):
    """Перцептивный хеш картинок и MinHash текста."""

    def pdq(self, image: bytes) -> PdqHash: ...

    def minhash(self, text: str) -> bytes: ...
