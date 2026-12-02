from pathlib import Path

from app.collectors.tg_web import Post, extract_discovery, is_social, norm_name, parse

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "tg_page.html"


def test_parse_fixture() -> None:
    posts = parse(FIXTURE.read_text(encoding="utf-8"), "demo_fin_news")
    assert len(posts) >= 10
    nums = [p.num for p in posts]
    assert len(set(nums)) == len(nums)
    assert all(n > 0 for n in nums)
    assert any(p.text for p in posts)
    assert all(p.date for p in posts)
    # links of the channel to itself are dropped
    for p in posts:
        assert not any("t.me/demo_fin_news" in h.lower() for h in p.links)


def test_parse_skips_bad_data_post() -> None:
    html = (
        '<div class="tgme_widget_message" data-post="chan/abc"></div>'
        '<div class="tgme_widget_message" data-post="chan/7">'
        '<div class="tgme_widget_message_text">hi <a href="https://example.uz/x">x</a></div>'
        '<time datetime="2026-12-01T10:00:00+00:00"></time></div>'
    )
    posts = parse(html, "chan")
    assert [p.num for p in posts] == [7]
    assert posts[0].links == ["https://example.uz/x"]
    assert posts[0].date == "2026-12-01T10:00:00+00:00"


def test_parse_forwarded() -> None:
    html = (
        '<div class="tgme_widget_message" data-post="chan/9">'
        '<div class="tgme_widget_message_forwarded_from">Forwarded from '
        '<a class="tgme_widget_message_forwarded_from_name" href="https://t.me/SourceChan/12">Src</a>'
        "</div></div>"
    )
    (post,) = parse(html, "chan")
    assert post.fwd == "https://t.me/SourceChan/12"
    assert post.links == []


def test_norm_name() -> None:
    assert norm_name("@KunUzOfficial") == "kunuzofficial"
    assert norm_name("https://t.me/daryo/123") == "daryo"
    assert norm_name("t.me/gazetauz") == "gazetauz"
    assert norm_name("joinchat") is None
    assert norm_name("tezpul_bot") is None
    assert norm_name("abc") is None


def test_extract_discovery() -> None:
    post = Post(
        num=1,
        text="Подписывайтесь на @NewChannel и @mega_bot, пишите на mail@example.com",
        date=None,
        links=[
            "https://t.me/OtherChan/55",
            "https://t.me/joinchat/AAAA",
            "https://t.me/s/ignored",
            "https://t.me/credit_bot?start=1",
            "https://www.Bank.uz/credit",
            "https://instagram.com/bank",
            "tg://resolve?domain=x",
        ],
        fwd="https://t.me/ForwardSrc/3",
    )
    channels, domains = extract_discovery(post)
    assert channels == {"newchannel", "otherchan", "forwardsrc"}
    assert domains == ["bank.uz", "instagram.com"]
    assert [d for d in domains if not is_social(d)] == ["bank.uz"]
