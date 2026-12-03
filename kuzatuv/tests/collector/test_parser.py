"""Парсер t.me/s и embed (раздел 7.1, п. 2, 4, 6; приёмка: фикстура Daryo ≥ 15 постов со всеми полями)."""

from __future__ import annotations

import re
from datetime import UTC, datetime

import pytest

from kuzatuv.collector.parser import (
    EmbedParseError,
    extract_mentions,
    has_reklama_mark,
    parse_channel_page,
    parse_embed,
    parse_views,
    username_from_tme_url,
)


def test_daryo_fixture_is_real_page(daryo_html: str) -> None:
    # реальная страница t.me/s/daryo (скачана curl без авторизации), а не самодельная
    assert "tgme_channel_info" in daryo_html and "js-message_history" in daryo_html
    assert len(re.findall(r'data-post="Daryo/\d+"', daryo_html)) >= 15


def test_daryo_fixture_parses_at_least_15_posts_with_all_fields(daryo_html: str) -> None:
    page = parse_channel_page(daryo_html)
    assert page.username == "daryo"
    assert page.title == "Daryo | Rasmiy kanal"
    assert page.subscribers == 537_000
    assert len(page.posts) >= 15
    ids = [p.message_id for p in page.posts]
    assert ids == sorted(ids) and len(set(ids)) == len(ids)
    assert page.before == min(ids)  # ссылка «ещё» → ?before=<message_id>
    for post in page.posts:
        assert post.username == "Daryo"  # из data-post
        assert post.message_id > 139000
        assert isinstance(post.published_at, datetime) and post.published_at.tzinfo is not None
        assert post.text_raw and len(post.text_raw) > 50
        assert post.views is not None and post.views > 1000
        assert post.links and all(link.startswith("http") for link in post.links)
        assert post.image_urls and all(u.startswith("https://cdn") for u in post.image_urls)
        assert "<div" in post.html and f"Daryo/{post.message_id}" in post.html
        assert len(post.text_sha256) == 64
        assert isinstance(post.mentions, list)


def test_daryo_first_post_exact_values(daryo_html: str) -> None:
    post = parse_channel_page(daryo_html).posts[0]
    assert post.message_id == 139798
    assert post.published_at == datetime(2026, 12, 2, 11, 7, 54, tzinfo=UTC)
    assert post.views == 61_100
    assert post.text_raw.startswith("O‘zbekistonda yangi davlat mukofotlari ta’sis etiladi\n\nMukofotlar")
    assert "Batafsil — https://daryo.uz/p/727002/" in post.text_raw
    assert "👉" in post.text_raw  # эмодзи — текст, а не картинка
    assert post.links == ["https://daryo.uz/p/727002/", "https://t.me/daryo"]
    assert len(post.image_urls) == 1  # эмодзи (background-image) не считается картинкой поста
    assert post.mentions == []  # «@daryo» — сам канал


def test_daryo_ad_post_has_reklama_mark(daryo_html: str) -> None:
    marked = [p for p in parse_channel_page(daryo_html).posts if p.has_reklama_mark]
    assert [p.message_id for p in marked] == [139808]  # реклама HUMO с пометкой «Reklama huquqi asosida»


def test_cyrillic_and_latin_text_kept_as_is(make_page) -> None:  # type: ignore[no-untyped-def]
    text = "Янги акция! Chegirma 50%\nТошкентда қизиқарли"
    page = parse_channel_page(make_page("syn_news", [5], texts={5: text}))
    assert page.posts[0].text_raw == text  # нормализация не затирает оригинал


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("61.1K", 61_100),
        ("1.2K", 1_200),
        ("3.4M", 3_400_000),
        ("987", 987),
        ("1,234", 1_234),
        ("12K", 12_000),
        ("", None),
        (None, None),
        ("abc", None),
    ],
)
def test_parse_views(raw: str | None, expected: int | None) -> None:
    assert parse_views(raw) == expected


@pytest.mark.parametrize(
    "text",
    [
        "Chegirma! #reklama",
        "Bonus kod: X1 #Reklama",
        "Reklama huquqi asosida",
        "РЕКЛАМА. Скидки",
        "Скидки до 50% (реклама)",
        "#реклама Новый магазин",
        "Sale #ad",
        "Sale #AD!",
        "Рeклама",  # латинская «e» внутри кириллического слова
    ],
)
def test_reklama_mark_positive(text: str) -> None:
    assert has_reklama_mark(text)


@pytest.mark.parametrize(
    "text",
    [
        "advokat xizmatlari",
        "Fresh salad bar",
        "ad hoc",  # без решётки — не пометка
        "Reklamachi kerak",  # другое слово
        "",
        None,
    ],
)
def test_reklama_mark_negative(text: str | None) -> None:
    assert not has_reklama_mark(text)


def test_extract_mentions() -> None:
    text = "Kanal: @Syn_Promo va t.me/other_chan, pochta info@daryo.uz, bot @bonus_kazino_bot"
    links = [
        "https://t.me/joinchat/AAAA",
        "https://t.me/s/third_chan",
        "https://t.me/promo_bot?start=X1",
        "https://x.uz",
    ]
    assert extract_mentions(text, links, exclude="syn_news") == [
        "syn_promo",
        "bonus_kazino_bot",
        "other_chan",
        "third_chan",
        "promo_bot",
    ]
    assert extract_mentions("@syn_news и @SYN_NEWS", exclude="Syn_News") == []


def test_username_from_tme_url() -> None:
    assert username_from_tme_url("https://t.me/s/Daryo") == "Daryo"
    assert username_from_tme_url("t.me/daryo/139798") == "daryo"
    assert username_from_tme_url("https://t.me/+AbCdEf") is None
    assert username_from_tme_url("https://t.me/joinchat/xyz") is None
    assert username_from_tme_url("https://example.com/daryo") is None


def test_links_buttons_reply_and_forward() -> None:
    html = """
    <div class="tgme_widget_message" data-post="syn_ads/7">
      <div class="tgme_widget_message_forwarded_from">Forwarded from
        <a class="tgme_widget_message_forwarded_from_name" href="https://t.me/origin_chan/55">Origin</a></div>
      <a class="tgme_widget_message_reply" href="https://t.me/syn_ads/3">
        <div class="tgme_widget_message_text">цитата старого поста https://old.example</div>
        <i class="tgme_widget_message_reply_thumb" style="background-image:url('https://cdn4.telesco.pe/r.jpg')"></i>
      </a>
      <div class="tgme_widget_message_text">Bonus! <a href="https://win.example/?ref=syn">win.example</a>
        Tel: <a href="tel:+998901234567">+998 90 123 45 67</a></div>
      <a class="tgme_widget_message_link_preview" href="https://win.example/landing">
        <i class="link_preview_image" style="background-image:url('https://cdn4.telesco.pe/preview.jpg')"></i></a>
      <div class="tgme_widget_message_inline_keyboard">
        <a class="tgme_widget_message_inline_button url_button" href="https://t.me/bonus_bot?start=PROMO">Olish</a></div>
      <span class="tgme_widget_message_views">3.4M</span>
      <a class="tgme_widget_message_date" href="https://t.me/syn_ads/7">
        <time datetime="2026-12-01T10:00:00+00:00"></time></a>
    </div>"""
    post = parse_channel_page(html).posts[0]
    assert post.text_raw.startswith("Bonus!") and "цитата" not in post.text_raw  # текст ответа не наш текст
    assert post.links == [
        "https://win.example/?ref=syn",
        "tel:+998901234567",
        "https://win.example/landing",
        "https://t.me/bonus_bot?start=PROMO",
        "https://t.me/origin_chan/55",
    ]
    assert post.image_urls == ["https://cdn4.telesco.pe/preview.jpg"]  # превью ответа — не картинка поста
    assert post.forwarded_from == "origin_chan"
    assert set(post.mentions) == {"bonus_bot", "origin_chan"}
    assert post.views == 3_400_000


def test_album_page_media_group(fixture_html) -> None:  # type: ignore[no-untyped-def]
    page = parse_channel_page(fixture_html("uzreport_album.html"))
    albums = {p.message_id: p.media_group_ids for p in page.posts if p.media_group_ids}
    assert albums == {69852: [69852, 69853], 69866: [69866, 69867, 69868]}
    album = next(p for p in page.posts if p.message_id == 69852)
    assert len(album.image_urls) == 2


def test_embed_found(fixture_html, daryo_html: str) -> None:  # type: ignore[no-untyped-def]
    result = parse_embed(fixture_html("embed_found.html"))
    assert result.status == "found" and not result.deleted
    assert result.post is not None and result.post.message_id == 139798
    # тот же текст, что и в ленте t.me/s → правка не мерещится
    assert result.post.text_sha256 == parse_channel_page(daryo_html).posts[0].text_sha256


def test_embed_not_found(fixture_html) -> None:  # type: ignore[no-untyped-def]
    result = parse_embed(fixture_html("embed_not_found.html"))
    assert result.status == "not_found" and result.deleted and result.post is None


def test_embed_album(fixture_html) -> None:  # type: ignore[no-untyped-def]
    result = parse_embed(fixture_html("embed_album.html"))
    assert result.status == "album" and not result.deleted
    assert result.media_group_ids == [69852, 69853]


def test_embed_garbage_is_not_deletion() -> None:
    with pytest.raises(EmbedParseError):
        parse_embed("<html><body>Too many requests</body></html>")


def test_data_url_images_supported(make_page) -> None:  # type: ignore[no-untyped-def]
    html = make_page("syn_news", [1]).replace(
        '<div class="tgme_widget_message_text',
        '<a class="tgme_widget_message_photo_wrap" style="background-image:url(\'data:image/png;base64,AAAA\')"></a>'
        '<div class="tgme_widget_message_text',
    )
    assert parse_channel_page(html).posts[0].image_urls == ["data:image/png;base64,AAAA"]
