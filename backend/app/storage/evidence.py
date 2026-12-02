"""Raw evidence (HTML, screenshots, Telegram images / video / voice) in MinIO / S3."""

import hashlib
import io
from datetime import UTC, datetime

from minio import Minio

from app.core.config import settings

CONTENT_TYPES = {
    "html": "text/html; charset=utf-8",
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "webp": "image/webp",
    "gif": "image/gif",
    "mp4": "video/mp4",
    "webm": "video/webm",
    "ogg": "audio/ogg",
    "oga": "audio/ogg",
    "mp3": "audio/mpeg",
}

_client: Minio | None = None
_bucket_ready = False


def get_client() -> Minio:
    global _client
    if _client is None:
        _client = Minio(
            settings.MINIO_ENDPOINT,
            access_key=settings.MINIO_ACCESS_KEY,
            secret_key=settings.MINIO_SECRET_KEY,
            secure=False,
        )
    return _client


def ensure_bucket() -> None:
    global _bucket_ready
    if _bucket_ready:
        return
    client = get_client()
    if not client.bucket_exists(settings.MINIO_BUCKET):
        client.make_bucket(settings.MINIO_BUCKET)
    _bucket_ready = True


def put_bytes(data: bytes, kind: str, ext: str) -> tuple[str, str]:
    """Store `data`, return (key, sha256). Key: YYYY/MM/DD/<sha256>.<ext>."""
    ensure_bucket()
    sha256 = hashlib.sha256(data).hexdigest()
    key = f"{datetime.now(UTC):%Y/%m/%d}/{sha256}.{ext}"
    get_client().put_object(
        settings.MINIO_BUCKET,
        key,
        io.BytesIO(data),
        length=len(data),
        content_type=CONTENT_TYPES.get(ext, "application/octet-stream"),
        metadata={"kind": kind},
    )
    return key, sha256


def get_bytes(key: str) -> bytes:
    """Read a stored object back."""
    resp = get_client().get_object(settings.MINIO_BUCKET, key)
    try:
        return resp.read()
    finally:
        resp.close()
        resp.release_conn()
