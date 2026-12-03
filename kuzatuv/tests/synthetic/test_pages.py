"""Страницы каналов в разметке t.me/s: разбираются selectolax так же, как настоящие (раздел 7.1 п.2)."""

from __future__ import annotations

import base64
import hashlib
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from selectolax.lexbor import LexborHTMLParser as HTMLParser

BG_URL = re.compile(r"background-image:url\('([^']+)'\)")


def _text_with_breaks(node) -> str:
    html = node.html
    inner = html[html.index(">") + 1 : html.rindex("<")]
    inner = inner.replace("<br/>", "\n").replace("<br>", "\n")
    return HTMLParser(f"<div>{inner}</div>").css_first("div").text(deep=True)


def test_pages_parse_like_tme(manifest: dict[str, Any], generated: dict[str, Path]) -> None:
    by_key = {(p["username"], p["message_id"]): p for p in manifest["posts"]}
    total = 0
    for ch in manifest["channels"]:
        tree = HTMLParser((generated["out"] / ch["page"]).read_text(encoding="utf-8"))
        assert tree.css_first(".tgme_channel_info_header_username a").text() == f"@{ch['username']}"
        assert tree.css_first(".tgme_channel_info_header_title span").text() == ch["title"]
        assert tree.css_first(".tgme_channel_info_counter .counter_value").text()
        messages = tree.css(".tgme_widget_message[data-post]")
        ids = []
        for msg in messages:
            username, mid = msg.attributes["data-post"].split("/")
            assert username == ch["username"]
            post = by_key[(username, int(mid))]
            ids.append(int(mid))
            # время
            dt = datetime.fromisoformat(msg.css_first("time").attributes["datetime"])
            assert dt == datetime.fromisoformat(post["published_at"])
            # текст и ссылки
            text_node = msg.css_first(".tgme_widget_message_text")
            assert _text_with_breaks(text_node) == post["text"]
            hrefs = [a.attributes["href"] for a in text_node.css("a")]
            for link in post["links"]:
                assert link in hrefs
            # просмотры
            assert msg.css_first(".tgme_widget_message_views").text()
            # картинка — data URI с исходными байтами (sha256 совпадает с manifest)
            photo = msg.css_first(".tgme_widget_message_photo_wrap")
            if post["image"]:
                m = BG_URL.search(photo.attributes["style"])
                assert m and m.group(1).startswith("data:image/jpeg;base64,")
                data = base64.b64decode(m.group(1).split(",", 1)[1])
                assert hashlib.sha256(data).hexdigest() == manifest["images"][post["image"]]["sha256"]
                assert photo.attributes["href"] == post["permalink"]
            else:
                assert photo is None
            date_link = msg.css_first("a.tgme_widget_message_date").attributes["href"]
            assert date_link == post["permalink"]
        assert ids == sorted(ch["message_ids"])
        total += len(ids)
    assert total == len(manifest["posts"])


def test_mentions_and_hashtags_rendered(manifest: dict[str, Any], generated: dict[str, Path]) -> None:
    page = (generated["out"] / "pages" / "syn_kino_tv.html").read_text(encoding="utf-8")
    assert '<a href="https://t.me/syn_luckyspin_bot">@syn_luckyspin_bot</a>' in page
    noise = (generated["out"] / "pages" / "syn_ob_havo.html").read_text(encoding="utf-8")
    assert '<a href="?q=%23reklama">#reklama</a>' in noise


def test_pages_escape_text(synth) -> None:
    ch = synth.Channel("syn_x", "X <b>", 10, "noise")
    post = synth.Post(
        key="x",
        username="syn_x",
        message_id=5,
        published_at=datetime.fromisoformat("2026-12-01T00:00:00+00:00"),
        text="<script>alert(1)</script> & https://a.example/?q=<x>",
        kind="noise_news",
    )
    page = synth.render_channel_page(ch, [post], {})
    assert "<script>alert(1)</script>" not in page
    assert "&lt;script&gt;" in page and "X &lt;b&gt;" in page
