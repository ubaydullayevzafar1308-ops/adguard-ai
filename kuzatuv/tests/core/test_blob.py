"""BlobStore — разделы 6.3 и 10 ТЗ: адресация по SHA-256, дедупликация, запрет перезаписи."""

from __future__ import annotations

import hashlib
import os
import stat

import pytest

from kuzatuv.core.blob import (
    BlobCorruptedError,
    BlobNotFoundError,
    BlobOverwriteError,
    LocalBlobStore,
    get_blob_store,
)
from kuzatuv.core.ports import BlobStore


async def test_put_get_roundtrip(blob_store: LocalBlobStore) -> None:
    data = b"<html>post</html>"
    sha = await blob_store.put(data, "text/html")
    assert sha == hashlib.sha256(data).hexdigest()
    assert await blob_store.get(sha) == data
    assert await blob_store.exists(sha)
    meta = await blob_store.meta(sha)
    assert meta.content_type == "text/html" and meta.size == len(data)
    # путь = sha256
    assert blob_store.path(sha).name == sha


async def test_dedup_same_content_written_once(blob_store: LocalBlobStore) -> None:
    sha1 = await blob_store.put(b"same", "image/jpeg")
    mtime = blob_store.path(sha1).stat().st_mtime_ns
    sha2 = await blob_store.put(b"same", "image/jpeg")
    assert sha1 == sha2
    assert blob_store.path(sha1).stat().st_mtime_ns == mtime
    files = [p for p in blob_store.root.rglob("*") if p.is_file() and not p.name.endswith(".meta.json")]
    assert len(files) == 1


async def test_files_are_read_only(blob_store: LocalBlobStore) -> None:
    sha = await blob_store.put(b"evidence", "text/plain")
    mode = blob_store.path(sha).stat().st_mode
    assert not mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH)


async def test_overwrite_forbidden(blob_store: LocalBlobStore) -> None:
    sha = await blob_store.put(b"original", "text/plain")
    path = blob_store.path(sha)
    os.chmod(path, 0o644)
    path.write_bytes(b"tampered!")  # подмена файла на диске
    with pytest.raises(BlobOverwriteError):
        await blob_store.put(b"original", "text/plain")
    with pytest.raises(BlobCorruptedError):
        await blob_store.get(sha)


async def test_not_found_and_bad_sha(blob_store: LocalBlobStore) -> None:
    with pytest.raises(BlobNotFoundError):
        await blob_store.get("0" * 64)
    for bad in ("../../etc/passwd", "ABC", "g" * 64, "0" * 63):
        with pytest.raises(ValueError):
            await blob_store.get(bad)


async def test_empty_and_binary(blob_store: LocalBlobStore) -> None:
    sha = await blob_store.put(b"", "application/octet-stream")
    assert await blob_store.get(sha) == b""
    data = bytes(range(256)) * 10
    assert await blob_store.get(await blob_store.put(data, "image/png")) == data


async def test_put_requires_bytes(blob_store: LocalBlobStore) -> None:
    with pytest.raises(TypeError):
        await blob_store.put("строка", "text/plain")  # type: ignore[arg-type]


def test_protocol_and_override(blob_store: LocalBlobStore) -> None:
    assert isinstance(blob_store, BlobStore)
    assert get_blob_store() is blob_store  # фикстура подменяет процессное хранилище
