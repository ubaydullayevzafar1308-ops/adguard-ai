"""Фикстуры smart_search: подмена inference (без весов) и collector (посты в памяти).

* ``fake_inference`` — ``pdq_variants``/``pdq``/``clip``/``clip_batch``/``ocr`` по зарегистрированным байтам
  картинки (неизвестная картинка → ``ValueError``, как битый файл). ``minhash``/``jaccard`` — настоящие
  (datasketch, лёгкие).
* ``fake_collector`` — ``get_post``/``get_posts``/``get_channel_by_username`` по постам, добавленным в тесте.
"""

from __future__ import annotations

import io
import random
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import pytest

from kuzatuv.core.blob import sha256_hex
from kuzatuv.core.ports import OcrWord


def make_png(seed: int, size: tuple[int, int] = (32, 24)) -> bytes:
    """Маленькая уникальная PNG-картинка (байты зависят от seed)."""
    from PIL import Image

    rnd = random.Random(seed)
    img = Image.new("RGB", size, (rnd.randrange(256), rnd.randrange(256), rnd.randrange(256)))
    for _ in range(20):
        img.putpixel((rnd.randrange(size[0]), rnd.randrange(size[1])), (rnd.randrange(256), 0, 0))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def unit(vec: list[float]) -> list[float]:
    norm = sum(x * x for x in vec) ** 0.5
    return [x / norm for x in vec]


def random_vector(seed: int) -> list[float]:
    rnd = random.Random(seed)
    return unit([rnd.gauss(0, 1) for _ in range(512)])


def blend(base: list[float], other: list[float], weight: float) -> list[float]:
    """Вектор с заданной «примесью» другого: cosine с base падает с ростом weight."""
    return unit([(1 - weight) * a + weight * b for a, b in zip(base, other, strict=True)])


def random_bits(seed: int) -> str:
    rnd = random.Random(seed)
    return "".join(rnd.choice("01") for _ in range(256))


def flip_bits(bits: str, count: int, seed: int = 0) -> str:
    rnd = random.Random(seed)
    idx = set(rnd.sample(range(256), count))
    return "".join(("1" if b == "0" else "0") if i in idx else b for i, b in enumerate(bits))


class _Result(tuple):
    """Как inference.PdqResult: ``(bits, quality)`` + model/version."""

    def __new__(cls, bits: str, quality: int):  # type: ignore[no-untyped-def]
        obj = super().__new__(cls, (bits, quality))
        obj.model = "fake-pdq"
        obj.version = "1"
        return obj


class _Vec(list):
    model = "fake-clip"
    version = "1"


@dataclass
class FakeImage:
    pdq: str
    clip: list[float]
    variants: list[str] = field(default_factory=list)
    ocr: str = ""
    quality: int = 90


class FakeInference:
    def __init__(self) -> None:
        self.images: dict[str, FakeImage] = {}
        self.calls: dict[str, int] = {"pdq_variants": 0, "clip_batch": 0, "ocr": 0}
        self.clip_error: Exception | None = None

    def register(self, data: bytes, spec: FakeImage) -> bytes:
        self.images[sha256_hex(data)] = spec
        return data

    def _spec(self, data: bytes) -> FakeImage:
        spec = self.images.get(sha256_hex(bytes(data)))
        if spec is None:
            raise ValueError("cannot identify image file")
        return spec

    def pdq_variants(self, data: bytes) -> list[_Result]:
        self.calls["pdq_variants"] += 1
        spec = self._spec(data)
        return [_Result(spec.pdq, spec.quality), *(_Result(v, spec.quality) for v in spec.variants)]

    def pdq(self, data: bytes) -> _Result:
        spec = self._spec(data)
        return _Result(spec.pdq, spec.quality)

    def clip_batch(self, images: list[bytes]) -> list[_Vec]:
        self.calls["clip_batch"] += 1
        if self.clip_error is not None:
            raise self.clip_error
        return [_Vec(self._spec(d).clip) for d in images]

    def clip(self, data: bytes) -> _Vec:
        return self.clip_batch([data])[0]

    def ocr(self, data: bytes) -> list[OcrWord]:
        self.calls["ocr"] += 1
        spec = self._spec(data)
        return [OcrWord(w, 0.9, (0, 0, 10, 10)) for w in spec.ocr.split()]


@pytest.fixture
def fake_inference(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeInference]:
    import kuzatuv.inference.service as inf

    fake = FakeInference()
    for name in ("pdq_variants", "pdq", "clip_batch", "clip", "ocr"):
        monkeypatch.setattr(inf, name, getattr(fake, name))
    yield fake


@dataclass
class FakePost:
    id: int
    channel_id: int
    username: str
    message_id: int
    text_raw: str | None = None
    links: list[str] = field(default_factory=list)
    mentions: list[str] = field(default_factory=list)
    media: list[str] = field(default_factory=list)
    published_at: datetime | None = None
    is_stub: bool = False

    @property
    def permalink(self) -> str:
        return f"https://t.me/{self.username}/{self.message_id}"


@dataclass
class FakeChannel:
    id: int
    username: str


class FakeCollector:
    def __init__(self) -> None:
        self.posts: dict[int, FakePost] = {}
        self.channels: dict[str, FakeChannel] = {}
        self._base = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)

    def channel(self, username: str) -> FakeChannel:
        if username not in self.channels:
            self.channels[username] = FakeChannel(len(self.channels) + 1, username)
        return self.channels[username]

    def add_post(
        self, post_id: int, username: str, text: str | None = None, media: list[str] | None = None, **kw: object
    ) -> FakePost:
        ch = self.channel(username)
        post = FakePost(
            id=post_id,
            channel_id=ch.id,
            username=username,
            message_id=100 + post_id,
            text_raw=text,
            media=list(media or []),
            published_at=self._base + timedelta(minutes=post_id),
            **kw,  # type: ignore[arg-type]
        )
        self.posts[post_id] = post
        return post

    async def get_post(self, session, post_id):  # type: ignore[no-untyped-def]
        return self.posts.get(post_id)

    async def get_posts(self, session, ids):  # type: ignore[no-untyped-def]
        return [self.posts[i] for i in ids if i in self.posts]

    async def get_channel_by_username(self, session, username):  # type: ignore[no-untyped-def]
        return self.channels.get(username.lower().lstrip("@"))


@pytest.fixture
def fake_collector(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeCollector]:
    import kuzatuv.collector.service as collector

    fake = FakeCollector()
    for name in ("get_post", "get_posts", "get_channel_by_username"):
        monkeypatch.setattr(collector, name, getattr(fake, name))
    yield fake


@pytest.fixture
def helpers():  # type: ignore[no-untyped-def]
    """Генераторы тестовых данных (импорт из conftest в тестах не используем — --import-mode=importlib)."""
    from types import SimpleNamespace

    return SimpleNamespace(
        make_png=make_png,
        random_vector=random_vector,
        blend=blend,
        random_bits=random_bits,
        flip_bits=flip_bits,
        FakeImage=FakeImage,
    )
