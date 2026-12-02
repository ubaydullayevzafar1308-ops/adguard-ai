"""Download media of Telegram ad posts (images, video <= 5 min / 100 MB, voice).

Only what the public web preview t.me/s gives a direct URL for. No OCR / STT here.
"""

from typing import Any

import httpx

from app.collectors.tg_web import MAX_MEDIA_SECONDS, USER_AGENT

MAX_BYTES = 100 * 1024 * 1024
TIMEOUT = httpx.Timeout(30.0, read=60.0)
EXT_BY_TYPE = {
    "image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "image/gif": "gif",
    "video/mp4": "mp4", "video/webm": "webm",
    "audio/ogg": "ogg", "audio/mpeg": "mp3", "audio/mp4": "mp4",
}  # fmt: skip
DEFAULT_EXT = {"image": "jpg", "video": "mp4", "audio": "ogg"}


class TooLarge(Exception):
    pass


def wanted(item: dict[str, Any]) -> str | None:
    """Reason to skip a media item, or None."""
    if item.get("kind") not in DEFAULT_EXT:
        return "kind"
    duration = item.get("duration")
    if item["kind"] in ("video", "audio") and duration and duration > MAX_MEDIA_SECONDS:
        return "too_long"
    return None


def ext_for(kind: str, content_type: str) -> str:
    return EXT_BY_TYPE.get(
        content_type.split(";")[0].strip().lower(), DEFAULT_EXT[kind]
    )


def download(client: httpx.Client, item: dict[str, Any]) -> tuple[bytes, str]:
    """(data, ext); raises TooLarge over 100 MB, httpx errors on failure."""
    with client.stream("GET", item["url"]) as resp:
        resp.raise_for_status()
        if int(resp.headers.get("content-length") or 0) > MAX_BYTES:
            raise TooLarge(resp.headers["content-length"])
        body = bytearray()
        for chunk in resp.iter_bytes():
            body += chunk
            if len(body) > MAX_BYTES:
                raise TooLarge(f">{MAX_BYTES}")
        return bytes(body), ext_for(item["kind"], resp.headers.get("content-type", ""))


def make_client() -> httpx.Client:
    return httpx.Client(
        timeout=TIMEOUT, headers={"User-Agent": USER_AGENT}, follow_redirects=True
    )
