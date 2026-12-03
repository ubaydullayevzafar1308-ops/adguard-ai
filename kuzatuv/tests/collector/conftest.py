"""Фикстуры тестов collector: сохранённые страницы t.me и генератор страниц в разметке t.me/s."""

from __future__ import annotations

import base64
import html as html_lib
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"

#: 1×1 PNG — «картинка поста» для моков CDN
PNG_1PX = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


@pytest.fixture
def fixture_html() -> Callable[[str], str]:
    def _read(name: str) -> str:
        return (FIXTURES / name).read_text(encoding="utf-8")

    return _read


@pytest.fixture
def daryo_html(fixture_html: Callable[[str], str]) -> str:
    return fixture_html("daryo.html")


def _message_html(
    username: str,
    mid: int,
    text: str,
    published_at: datetime,
    views: str,
    image_url: str | None,
    group_ids: list[int] | None,
) -> str:
    media = ""
    if group_ids:
        items = "".join(
            f'<a class="tgme_widget_message_photo_wrap grouped_media_wrap" '
            f"style=\"background-image:url('https://cdn4.telesco.pe/file/{username}_{g}.jpg')\" "
            f'href="https://t.me/{username}/{g}?single"></a>'
            for g in group_ids
        )
        media = (
            '<div class="tgme_widget_message_grouped_wrap"><div class="tgme_widget_message_grouped">'
            f'<div class="tgme_widget_message_grouped_layer">{items}</div></div></div>'
        )
    elif image_url:
        media = (
            f'<a class="tgme_widget_message_photo_wrap" href="https://t.me/{username}/{mid}" '
            f"style=\"width:800px;background-image:url('{image_url}')\"></a>"
        )
    body = html_lib.escape(text).replace("\n", "<br/>")
    return (
        '<div class="tgme_widget_message_wrap js-widget_message_wrap">'
        f'<div class="tgme_widget_message js-widget_message" data-post="{username}/{mid}">'
        '<div class="tgme_widget_message_bubble">'
        f'{media}<div class="tgme_widget_message_text js-message_text" dir="auto">{body}</div>'
        '<div class="tgme_widget_message_footer"><div class="tgme_widget_message_info">'
        f'<span class="tgme_widget_message_views">{views}</span>'
        f'<span class="tgme_widget_message_meta"><a class="tgme_widget_message_date" '
        f'href="https://t.me/{username}/{mid}"><time datetime="{published_at.isoformat()}" class="time">'
        f"{published_at:%H:%M}</time></a></span></div></div></div></div></div>"
    )


@pytest.fixture
def make_page() -> Callable[..., str]:
    """Страница в разметке t.me/s: ``make_page("syn_news", [10, 11, 13], texts={11: "..."})``."""

    def _make(
        username: str,
        ids: list[int],
        *,
        texts: dict[int, str] | None = None,
        start: datetime | None = None,
        step_minutes: int = 10,
        title: str | None = None,
        subscribers: str = "12.5K",
        images: bool = False,
        albums: dict[int, list[int]] | None = None,
        views: str = "1.2K",
    ) -> str:
        start = start or datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
        texts = texts or {}
        albums = albums or {}
        msgs = []
        for mid in sorted(ids):
            published = start + timedelta(minutes=step_minutes * (mid - min(ids)))
            image = f"https://cdn4.telesco.pe/file/{username}_{mid}.jpg" if images else None
            msgs.append(
                _message_html(
                    username, mid, texts.get(mid, f"Post {mid} matni"), published, views, image, albums.get(mid)
                )
            )
        before = min(ids) if ids else 0
        more = (
            '<div class="tgme_widget_message_centered js-messages_more_wrap">'
            f'<a href="/s/{username}?before={before}" class="tme_messages_more js-messages_more" '
            f'data-before="{before}"></a></div>'
            if ids
            else ""
        )
        return (
            "<!DOCTYPE html><html><head><title>t.me</title></head><body>"
            '<div class="tgme_channel_info"><div class="tgme_channel_info_header">'
            '<div class="tgme_channel_info_header_title">'
            f'<span dir="auto">{html_lib.escape(title or username)}</span></div>'
            f'<div class="tgme_channel_info_header_username"><a href="https://t.me/{username}">@{username}</a></div>'
            '</div><div class="tgme_channel_info_counters"><div class="tgme_channel_info_counter">'
            f'<span class="counter_value">{subscribers}</span> <span class="counter_type">subscribers</span>'
            "</div></div></div>"
            f'<main class="tgme_main"><section class="tgme_channel_history js-message_history">{more}'
            + "".join(msgs)
            + "</section></main></body></html>"
        )

    return _make


@pytest.fixture
def make_embed() -> Callable[..., str]:
    """Ответ ``?embed=1``: найден / «Post not found» / альбом."""

    def _make(
        username: str,
        mid: int,
        *,
        status: str = "found",
        text: str | None = None,
        published_at: datetime | None = None,
        group_ids: list[int] | None = None,
    ) -> str:
        if status == "not_found":
            return (
                '<html><body class="widget_frame_base"><div class="tgme_widget_message_error" dir="auto">'
                "Post not found</div></body></html>"
            )
        published_at = published_at or datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
        msg = _message_html(
            username,
            mid,
            text if text is not None else f"Post {mid} matni",
            published_at,
            "2K",
            None,
            group_ids if status == "album" else None,
        )
        return f"<html><body class='widget_frame_base'>{msg}</body></html>"

    return _make


@pytest.fixture
def png_bytes() -> bytes:
    return PNG_1PX
