import uuid
from unittest.mock import patch

from app.api.routes.check import CheckTextIn, check_text
from app.api.routes.findings import evidence_response
from app.collectors import site_web, tg_media, tg_web
from app.models import Evidence

POST_HTML = """
<div class="tgme_widget_message" data-post="bank_uz/42">
  <a class="tgme_widget_message_photo_wrap" style="width:800px;background-image:url('https://cdn4.telesco.pe/file/a.jpg')"></a>
  <a class="tgme_widget_message_photo_wrap" style="background-image:url('https://cdn4.telesco.pe/file/a.jpg')"></a>
  <div class="tgme_widget_message_video_player">
    <video src="https://cdn4.telesco.pe/file/v.mp4?token=x" class="tgme_widget_message_video blured"></video>
    <video src="https://cdn4.telesco.pe/file/v.mp4?token=x" class="tgme_widget_message_video"></video>
    <time class="message_video_duration js-message_video_duration">0:55</time>
  </div>
  <div class="tgme_widget_message_video_player">
    <time class="message_video_duration">12:00</time>
    <div class="message_media_not_supported">Media is too big</div>
  </div>
  <audio class="tgme_widget_message_voice" src="https://cdn4.telesco.pe/file/voice.ogg"></audio>
  <time class="tgme_widget_message_voice_duration">1:05:00</time>
  <div class="tgme_widget_message_text">Kredit 24% yillik</div>
</div>
"""


def test_parse_media_kinds_dedupe_and_durations():
    [post] = tg_web.parse(POST_HTML, "bank_uz")
    assert post.media == [
        {
            "kind": "image",
            "url": "https://cdn4.telesco.pe/file/a.jpg",
            "duration": None,
        },
        {
            "kind": "video",
            "url": "https://cdn4.telesco.pe/file/v.mp4?token=x",
            "duration": 55,
        },
        {
            "kind": "audio",
            "url": "https://cdn4.telesco.pe/file/voice.ogg",
            "duration": 3900,
        },
    ]


def test_post_without_media():
    html = '<div class="tgme_widget_message" data-post="x_chan/1"><div class="tgme_widget_message_text">hi</div></div>'
    assert tg_web.parse(html, "x_chan")[0].media == []


def test_parse_duration():
    assert tg_web.parse_duration("0:55") == 55
    assert tg_web.parse_duration("1:02:03") == 3723
    assert tg_web.parse_duration("") is None
    assert tg_web.parse_duration("abc") is None


def test_media_limits():
    assert tg_media.wanted({"kind": "video", "duration": 300}) is None
    assert tg_media.wanted({"kind": "video", "duration": 301}) == "too_long"
    assert tg_media.wanted({"kind": "audio", "duration": 3900}) == "too_long"
    assert tg_media.wanted({"kind": "image", "duration": None}) is None
    assert tg_media.wanted({"kind": "document"}) == "kind"
    assert tg_media.ext_for("video", "video/mp4") == "mp4"
    assert tg_media.ext_for("audio", "audio/ogg; codecs=opus") == "ogg"
    assert tg_media.ext_for("image", "application/octet-stream") == "jpg"


def test_embed_url_is_single_post():
    assert tg_web.embed_url("bank_uz", 42) == "https://t.me/bank_uz/42?embed=1"


def _page(main: str) -> site_web.Page:
    html = f"<html><head><title>Bank</title></head><body><article><p>{main}</p></article></body></html>"
    return site_web.build_page("https://bank.uz/", "https://bank.uz/", html)


def test_needs_browser():
    short = _page("Loading...")
    assert short.body_chars < site_web.JS_MIN_CHARS
    assert site_web.needs_browser("ok", short)
    long_text = " ".join(["Kredit olish uchun ariza qoldiring, yillik foiz 24%."] * 10)
    assert not site_web.needs_browser("ok", _page(long_text))
    assert site_web.needs_browser("http_403", None)
    assert not site_web.needs_browser("http_404", None)
    assert not site_web.needs_browser("error", None)


def test_check_text_finds_and_quotes():
    text = "Кредит наличными за 15 минут! Гарантированный доход 30%. Звоните +998 90 123 45 67"
    out = check_text(CheckTextIn(text=text))
    assert out.is_ad is True
    assert out.ad_type in ("promo", "product_page", "aggregator")
    assert out.findings
    for f in out.findings:
        assert f.quote in text
        assert f.rule_title


def test_check_text_not_ad_still_returns_shape():
    out = check_text(CheckTextIn(text="Сегодня в Ташкенте солнечно."))
    assert out.is_ad is False
    assert out.ad_type is None
    assert out.findings == []


def _ev(kind: str, key: str) -> Evidence:
    return Evidence(id=uuid.uuid4(), observation_id=uuid.uuid4(), kind=kind,
                    storage_key=key, sha256="a" * 64)  # fmt: skip


def test_evidence_inline_for_media_download_for_html():
    with patch("app.api.routes.findings.get_bytes", return_value=b"x"):
        shot = evidence_response(_ev("screenshot", "2026/12/02/aa.jpg"))
        html = evidence_response(_ev("html", "2026/12/02/aa.html"))
        video = evidence_response(_ev("video", "2026/12/02/aa.mp4"))
    assert shot.media_type == "image/jpeg"
    assert shot.headers["content-disposition"].startswith("inline")
    assert video.media_type == "video/mp4"
    assert html.media_type == "application/octet-stream"
    assert html.headers["content-disposition"].startswith("attachment")
