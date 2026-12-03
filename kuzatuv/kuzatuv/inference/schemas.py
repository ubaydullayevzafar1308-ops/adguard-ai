"""Типы результатов inference (7.8): каждый результат несёт имя и версию модели.

Результаты совместимы с ожидаемыми простыми типами, чтобы соседям не нужно было их «распаковывать»:

* ``OcrWordResult`` — наследник ``core.ports.OcrWord`` (+ ``model``, ``version``; ``word`` — синоним ``text``);
* ``PdqResult`` — кортеж из двух элементов ``(bits, quality)`` (``bits, q = pdq(img)`` работает) с атрибутами
  ``bits``, ``quality``, ``model``, ``version``;
* ``Embedding`` — ``list[float]`` длины 512 (можно сразу писать в ``vector(512)``) с атрибутами ``model``, ``version``;
* ``MinHashBytes`` — ``bytes`` (можно сразу писать в ``bytea``) с атрибутами ``model``, ``version``.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from kuzatuv.core.ports import ModelInfo, OcrWord, PdqHash

__all__ = ["Embedding", "MinHashBytes", "ModelInfo", "OcrWordResult", "PdqResult"]


@dataclass(frozen=True, slots=True)
class OcrWordResult(OcrWord):
    """Слово OCR: ``text`` (синоним ``word``), ``confidence`` 0..1, ``bbox`` (x0, y0, x1, y1) в пикселях исходной
    картинки, ``model`` и ``version`` движка, который его распознал."""

    model: str = ""
    version: str = ""

    @property
    def word(self) -> str:
        return self.text

    def to_dict(self) -> dict[str, object]:
        return {
            "word": self.text,
            "confidence": self.confidence,
            "bbox": list(self.bbox),
            "model": self.model,
            "version": self.version,
        }


class PdqResult(tuple):
    """``(bits, quality)``: 256 символов '0'/'1' и качество PDQ 0..100, плюс ``model`` и ``version``.

    Атрибуты хранятся в ``__dict__`` экземпляра, а не в кортеже: распаковка ``bits, quality = r`` двухэлементная.
    """

    model: str
    version: str

    def __new__(cls, bits: str, quality: int, model: str = "", version: str = "") -> PdqResult:
        PdqHash(bits, int(quality))  # проверка формата (256 бит из '0'/'1')
        obj = super().__new__(cls, (bits, int(quality)))
        obj.model = model
        obj.version = version
        return obj

    @property
    def bits(self) -> str:
        return self[0]

    @property
    def quality(self) -> int:
        return self[1]

    def to_port(self) -> PdqHash:
        return PdqHash(self.bits, self.quality)

    def __repr__(self) -> str:
        return f"PdqResult(bits='{self.bits[:16]}…', quality={self.quality}, model={self.model!r})"


class Embedding(list):
    """L2-нормированный вектор CLIP (``list[float]``) с именем и версией модели."""

    def __init__(self, values: Iterable[float] = (), model: str = "", version: str = "") -> None:
        super().__init__(float(v) for v in values)
        self.model = model
        self.version = version


class MinHashBytes(bytes):
    """Сериализованный MinHash (``bytes``) с именем и версией алгоритма."""

    model: str
    version: str

    def __new__(cls, data: bytes, model: str = "", version: str = "") -> MinHashBytes:
        obj = super().__new__(cls, data)
        obj.model = model
        obj.version = version
        return obj
