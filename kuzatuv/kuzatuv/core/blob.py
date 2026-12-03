"""Файловое хранилище, адресуемое по SHA-256 (раздел 6.3, 10 ТЗ).

* путь файла = его sha256 (``<root>/<sha[:2]>/<sha>``), рядом ``<sha>.meta.json`` с content_type и размером;
* дедупликация: тот же файл второй раз не пишется;
* перезапись запрещена: файл создаётся атомарно через ``os.link`` (падает, если уже есть) и
  делается только для чтения;
* ``get`` проверяет хеш содержимого (порча файла -> ``BlobCorruptedError``).

MinioBlobStore — после MVP (TODO: Object Lock), раздел 1 «MinIO опционально».
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path

from kuzatuv.core.config import get_settings
from kuzatuv.core.ports import BlobMeta, BlobStore

_SHA_RE = re.compile(r"^[0-9a-f]{64}$")


class BlobError(Exception):
    pass


class BlobNotFoundError(BlobError, KeyError):
    pass


class BlobOverwriteError(BlobError):
    """Попытка записать по существующему адресу другое содержимое."""


class BlobCorruptedError(BlobError):
    pass


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def validate_sha256(sha256: str) -> str:
    if not isinstance(sha256, str) or not _SHA_RE.match(sha256):
        raise ValueError("Некорректный sha256: ожидается 64 символа [0-9a-f]")
    return sha256


class LocalBlobStore:
    """Реализация BlobStore на локальном диске."""

    def __init__(self, root: str | os.PathLike[str]) -> None:
        self.root = Path(root)

    # --- пути
    def path(self, sha256: str) -> Path:
        sha = validate_sha256(sha256)
        return self.root / sha[:2] / sha

    def _meta_path(self, sha256: str) -> Path:
        return self.path(sha256).with_name(f"{sha256}.meta.json")

    # --- синхронная часть (выполняется в потоке)
    def _put_sync(self, data: bytes, content_type: str) -> str:
        sha = sha256_hex(data)
        target = self.path(sha)
        if target.exists():
            if target.stat().st_size != len(data):
                # по адресу лежит что-то другое (порча диска) — заменять запрещено
                raise BlobOverwriteError(f"Файл {sha} уже существует и отличается; перезапись запрещена")
            return sha  # дедупликация: содержимое по адресу sha256 уже то же самое
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".tmp-", dir=target.parent)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            os.chmod(tmp_name, 0o444)
            try:
                os.link(tmp_name, target)  # атомарно и без перезаписи
            except FileExistsError:
                pass  # параллельная запись того же содержимого — это тот же файл
            meta = {"sha256": sha, "size": len(data), "content_type": content_type or "application/octet-stream"}
            meta_path = self._meta_path(sha)
            if not meta_path.exists():
                meta_tmp = meta_path.with_name(f".tmp-{sha}.meta.json")
                meta_tmp.write_text(json.dumps(meta), encoding="utf-8")
                try:
                    os.link(meta_tmp, meta_path)
                except FileExistsError:
                    pass
                finally:
                    meta_tmp.unlink(missing_ok=True)
        finally:
            Path(tmp_name).unlink(missing_ok=True)
        return sha

    def _get_sync(self, sha256: str) -> bytes:
        target = self.path(sha256)
        try:
            data = target.read_bytes()
        except FileNotFoundError:
            raise BlobNotFoundError(sha256) from None
        if sha256_hex(data) != sha256:
            raise BlobCorruptedError(f"Содержимое файла {sha256} не совпадает с его хешем")
        return data

    def _meta_sync(self, sha256: str) -> BlobMeta:
        target = self.path(sha256)
        if not target.exists():
            raise BlobNotFoundError(sha256)
        try:
            raw = json.loads(self._meta_path(sha256).read_text(encoding="utf-8"))
            content_type = str(raw.get("content_type") or "application/octet-stream")
        except FileNotFoundError:
            content_type = "application/octet-stream"
        return BlobMeta(sha256=sha256, size=target.stat().st_size, content_type=content_type)

    # --- BlobStore
    async def put(self, data: bytes, content_type: str) -> str:
        if not isinstance(data, bytes | bytearray | memoryview):
            raise TypeError("BlobStore.put принимает bytes")
        return await asyncio.to_thread(self._put_sync, bytes(data), content_type)

    async def get(self, sha256: str) -> bytes:
        return await asyncio.to_thread(self._get_sync, sha256)

    async def exists(self, sha256: str) -> bool:
        return await asyncio.to_thread(self.path(sha256).exists)

    async def meta(self, sha256: str) -> BlobMeta:
        return await asyncio.to_thread(self._meta_sync, sha256)


_store: BlobStore | None = None


def get_blob_store() -> BlobStore:
    """Процессное хранилище (по BLOB_DIR). Годится и как FastAPI-зависимость: ``Depends(get_blob_store)``."""
    global _store
    if _store is None:
        _store = LocalBlobStore(get_settings().blob_dir)
    return _store


def set_blob_store(store: BlobStore | None) -> None:
    """Подменить хранилище (тесты). ``None`` — вернуть по умолчанию."""
    global _store
    _store = store
