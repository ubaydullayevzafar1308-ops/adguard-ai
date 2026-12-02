"""Public Telegram channels via the web preview t.me/s/<name> (ported from crawler/tg_snowball.py)."""

import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from selectolax.lexbor import LexborHTMLParser

TG_HOST = "t.me"
USER_AGENT = "Mozilla/5.0 (compatible; tg-snowball/1.0)"
TIMEOUT = 20

MENTION_RE = re.compile(r"(?<![\w.@])@([a-zA-Z]\w{4,31})", re.ASCII)
TME_RE = re.compile(r"^https?://(?:www\.)?(?:t|telegram)\.me/([^/?#]+)", re.I)
NAME_RE = re.compile(r"^[a-zA-Z]\w{4,31}$", re.ASCII)
SKIP_NAMES = {
    "joinchat", "s", "share", "proxy", "addstickers",
    "c", "iv", "addlist", "addemoji", "socks", "setlanguage", "boost",
}  # fmt: skip
TG_DOMAINS = {"t.me", "telegram.me", "telegram.org", "telegram.dog"}
# Not interesting as advertiser domains.
SOCIAL_DOMAINS = TG_DOMAINS | {
    "instagram.com", "facebook.com", "fb.com", "fb.me", "youtube.com", "youtu.be",
    "x.com", "twitter.com", "tiktok.com", "vk.com", "ok.ru", "linkedin.com",
    "threads.net", "wa.me", "whatsapp.com", "play.google.com", "apps.apple.com",
}  # fmt: skip


MAX_MEDIA_SECONDS = 5 * 60
BG_URL_RE = re.compile(r"background-image:\s*url\(['\"]?([^'\")]+)['\"]?\)")


@dataclass
class Post:
    num: int
    text: str
    date: str | None
    links: list[str] = field(default_factory=list)
    fwd: str | None = None
    # [{"kind": image|video|audio, "url": ..., "duration": seconds | None}]
    media: list[dict[str, Any]] = field(default_factory=list)


def parse_duration(raw: str | None) -> int | None:
    """'0:55' / '1:02:03' -> seconds."""
    parts = (raw or "").strip().split(":")
    if len(parts) < 2 or not all(p.isdigit() for p in parts):
        return None
    secs = 0
    for p in parts:
        secs = secs * 60 + int(p)
    return secs


def parse_media(msg: Any) -> list[dict[str, Any]]:
    """Photos, videos (incl. round), voice messages that t.me/s gives a direct URL for.

    Videos too big for the web preview have no <video src> and are not listed.
    """
    out: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add(kind: str, url: str | None, duration: int | None = None) -> None:
        if url and url.startswith("https://") and url not in seen:
            seen.add(url)
            out.append({"kind": kind, "url": url, "duration": duration})

    for a in msg.css(".tgme_widget_message_photo_wrap"):
        m = BG_URL_RE.search(a.attributes.get("style") or "")
        add("image", m.group(1) if m else None)
    for pl in msg.css(
        ".tgme_widget_message_video_player, .tgme_widget_message_roundvideo_player"
    ):
        video = pl.css_first("video[src]")
        dur = pl.css_first(
            ".message_video_duration, .tgme_widget_message_roundvideo_duration"
        )
        add(
            "video",
            video.attributes.get("src") if video else None,
            parse_duration(dur.text() if dur else None),
        )
    for au in msg.css("audio.tgme_widget_message_voice[src]"):
        dur = msg.css_first(".tgme_widget_message_voice_duration")
        add(
            "audio",
            au.attributes.get("src"),
            parse_duration(dur.text() if dur else None),
        )
    return out


def norm_name(raw: str) -> str | None:
    """Channel name from '@name', 'name' or 't.me/name/...' -> lowercase 'name', else None."""
    raw = raw.strip()
    m = TME_RE.match(raw)
    if m:
        raw = m.group(1)
    raw = raw.removeprefix("t.me/").lstrip("@")
    if not NAME_RE.match(raw):
        return None
    name = raw.lower()
    if name in SKIP_NAMES or name.endswith("bot"):
        return None
    return name


def page_url(channel: str, before: int | None = None) -> str:
    return f"https://{TG_HOST}/s/{channel}" + (f"?before={before}" if before else "")


def fetch(
    channel: str, before: int | None = None, client: Any = None
) -> tuple[int, str]:
    """(status_code, html) of one t.me/s page, respecting the per-host rate limit."""
    import httpx

    from app.crawl.ratelimit import polite_get

    url = page_url(channel, before)
    if client is None:
        with httpx.Client(
            timeout=TIMEOUT, headers={"User-Agent": USER_AGENT}, follow_redirects=False
        ) as c:
            r = polite_get(c, url)
    else:
        r = polite_get(client, url)
    return r.status_code, r.text


def parse(html: str, channel: str) -> list[Post]:
    tree = LexborHTMLParser(html)
    channel = channel.lower()
    posts: list[Post] = []
    for msg in tree.css("div.tgme_widget_message"):
        data_post = msg.attributes.get("data-post") or ""
        try:
            num = int(data_post.rsplit("/", 1)[1])
        except IndexError, ValueError:
            continue
        text_node = msg.css_first(".tgme_widget_message_text")
        text = text_node.text(separator="\n").strip() if text_node else ""
        time_node = msg.css_first("time[datetime]")
        date = time_node.attributes.get("datetime") if time_node else None

        fwd = None
        fwd_node = msg.css_first(".tgme_widget_message_forwarded_from_name")
        if fwd_node is not None:
            a = fwd_node if fwd_node.tag == "a" else fwd_node.css_first("a[href]")
            if a is not None:
                fwd = a.attributes.get("href")

        links: list[str] = []
        for a in msg.css("a[href]"):
            href = a.attributes.get("href")
            if not href or href in links or href == fwd:
                continue
            m = TME_RE.match(href)
            if m and m.group(1).lower() == channel:  # channel's links to itself
                continue
            links.append(href)

        posts.append(
            Post(
                num=num,
                text=text,
                date=date,
                links=links,
                fwd=fwd,
                media=parse_media(msg),
            )  # fmt: skip
        )
    return posts


def embed_url(channel: str, num: int) -> str:
    """Single-post widget page (t.me/s/<channel>/<num> shows a whole feed)."""
    return f"https://{TG_HOST}/{channel}/{num}?embed=1"


def external_domains(links: list[str]) -> list[str]:
    out: list[str] = []
    for href in links:
        u = urlsplit(href)
        if u.scheme not in ("http", "https") or not u.hostname:
            continue
        d = u.hostname.lower().removeprefix("www.")
        if d not in TG_DOMAINS and d not in out:
            out.append(d)
    return out


def is_social(domain: str) -> bool:
    return any(domain == s or domain.endswith("." + s) for s in SOCIAL_DOMAINS)


def extract_discovery(post: Post) -> tuple[set[str], list[str]]:
    """(channels, external domains) mentioned in a post."""
    found: set[str | None] = set()
    if post.fwd:
        found.add(norm_name(post.fwd))
    for m in MENTION_RE.finditer(post.text):
        found.add(norm_name(m.group(1)))
    for href in post.links:
        if TME_RE.match(href):
            found.add(norm_name(href))
    found.discard(None)
    return {c for c in found if c is not None}, external_domains(post.links)
