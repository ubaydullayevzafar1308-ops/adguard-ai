"""Парсер публичных страниц Telegram: ``t.me/s/<username>`` и ``t.me/<username>/<id>?embed=1`` (раздел 7.1 ТЗ).

Только selectolax (lexbor). Никакой сети и БД — чистые функции над строкой HTML:

* :func:`parse_channel_page` — шапка канала (название, подписчики) + все сообщения ленты;
* :func:`parse_embed` — ответ embed-перепроверки: ``found`` / ``not_found`` («Post not found») / ``album``
  (в ответе есть медиа-группа);
* :func:`parse_views` — ``"61.1K"`` → ``61100``;
* :func:`has_reklama_mark` — пометка рекламы после нормализации (``core.text.normalize``);
* :func:`extract_mentions` — ``@username`` и ``t.me/<username>`` из текста и ссылок.

Картинки — URL из ``style="background-image:url(...)"`` у фото/превью видео/превью ссылок (эмодзи и аватарки
не картинки поста). Поддерживаются и ``data:``-URL (синтетика кладёт картинки прямо в HTML).
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlparse

from selectolax.lexbor import LexborHTMLParser, LexborNode

from kuzatuv.core.text import contains_term, normalize

# --------------------------------------------------------------------------- константы

TME_HOSTS = frozenset({"t.me", "www.t.me", "telegram.me", "www.telegram.me"})
#: Пути t.me, которые не являются username канала.
RESERVED_PATHS = frozenset(
    {
        "s",
        "joinchat",
        "addstickers",
        "addemoji",
        "share",
        "proxy",
        "socks",
        "iv",
        "c",
        "login",
        "setlanguage",
        "addtheme",
        "boost",
        "contact",
        "invoice",
        "i",
        "k",
        "a",
        "z",
        "dl",
        "apps",
        "blog",
        "faq",
        "privacy",
    }
)
USERNAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{3,31}$")
#: @упоминание в тексте: не часть e-mail/домена (перед ``@`` нет буквы/цифры/точки).
MENTION_RE = re.compile(r"(?<![\w.@/])@([A-Za-z][A-Za-z0-9_]{3,31})\b")
#: t.me/<username> в тексте (без схемы тоже).
TME_TEXT_RE = re.compile(r"(?i)(?<![\w.])(?:https?://)?(?:www\.)?(?:t|telegram)\.me/([A-Za-z][A-Za-z0-9_]{3,31})\b")
_BG_URL_RE = re.compile(r"background-image\s*:\s*url\(\s*(['\"]?)(.*?)\1\s*\)", re.I | re.S)
_BR_RE = re.compile(r"<br\s*/?>", re.I)
_VIEWS_RE = re.compile(r"^\s*([\d.,]+)\s*([KMB]?)\s*$", re.I)

#: Классы элементов с картинкой поста в background-image.
IMAGE_SELECTORS = (
    "a.tgme_widget_message_photo_wrap",
    "i.tgme_widget_message_video_thumb",
    "i.tgme_widget_message_roundvideo_thumb",
    ".link_preview_image",
    ".link_preview_right_image",
)

#: Пометки рекламы (раздел 7.1, п. 4) — сравниваются после нормализации по границам слов.
REKLAMA_MARKS = ("#reklama", "reklama", "реклама", "#ad")


# --------------------------------------------------------------------------- результаты


@dataclass(slots=True)
class ParsedPost:
    username: str  # как в data-post (регистр сохраняется; сравнение — по lower())
    message_id: int
    published_at: datetime | None
    text_raw: str
    html: str  # сырой HTML сообщения (доказательство)
    views: int | None
    links: list[str] = field(default_factory=list)
    mentions: list[str] = field(default_factory=list)
    image_urls: list[str] = field(default_factory=list)
    #: id сообщений медиа-группы (альбома), если это альбом: сам пост + скрытые в ленте элементы.
    media_group_ids: list[int] = field(default_factory=list)
    edited: bool = False
    forwarded_from: str | None = None

    @property
    def text_sha256(self) -> str:
        return hashlib.sha256(self.text_raw.encode("utf-8")).hexdigest()

    @property
    def html_bytes(self) -> bytes:
        return self.html.encode("utf-8")

    @property
    def has_reklama_mark(self) -> bool:
        return has_reklama_mark(self.text_raw)


@dataclass(slots=True)
class ChannelPage:
    username: str | None
    title: str | None
    subscribers: int | None
    posts: list[ParsedPost]
    #: значение ``data-before`` ссылки «ещё» (id, с которого грузится история ``?before=``)
    before: int | None = None

    @property
    def min_message_id(self) -> int | None:
        return min((p.message_id for p in self.posts), default=None)

    @property
    def max_message_id(self) -> int | None:
        return max((p.message_id for p in self.posts), default=None)


@dataclass(slots=True)
class EmbedResult:
    status: str  # "found" | "not_found" | "album"
    post: ParsedPost | None = None
    media_group_ids: list[int] = field(default_factory=list)

    @property
    def deleted(self) -> bool:
        return self.status == "not_found"


class EmbedParseError(ValueError):
    """Ответ embed не похож ни на пост, ни на «Post not found» (капча, ошибка сервера и т.п.)."""


# --------------------------------------------------------------------------- мелкие функции


def parse_views(raw: str | None) -> int | None:
    """``"61.1K"`` → 61100, ``"3.4M"`` → 3400000, ``"987"`` → 987; мусор → ``None``."""
    if not raw:
        return None
    m = _VIEWS_RE.match(raw.replace("\xa0", " "))
    if not m:
        return None
    number, suffix = m.group(1), m.group(2).upper()
    mult = {"": 1, "K": 1_000, "M": 1_000_000, "B": 1_000_000_000}[suffix]
    if suffix:
        number = number.replace(",", ".")
    else:
        number = number.replace(",", "").replace(".", "")
    try:
        return int(round(float(number) * mult))
    except ValueError:
        return None


def has_reklama_mark(text: str | None) -> bool:
    """В тексте есть ``#reklama``, ``reklama``, ``реклама`` или ``#ad`` (после нормализации, по границам слов).

    ``ad`` внутри слов (``advokat``, ``salad``) и ``ad`` без решётки пометкой не считаются.
    """
    if not text:
        return False
    nt = normalize(text)
    return any(contains_term(nt, mark) for mark in REKLAMA_MARKS)


def username_from_tme_url(url: str) -> str | None:
    """``https://t.me/somebot?start=x`` → ``somebot``; ``t.me/s/chan`` → ``chan``; служебные пути → ``None``."""
    raw = url.strip()
    if raw.startswith("//"):
        raw = "https:" + raw
    if "://" not in raw:
        raw = "https://" + raw
    try:
        parsed = urlparse(raw)
    except ValueError:
        return None
    if (parsed.hostname or "").lower() not in TME_HOSTS:
        return None
    parts = [p for p in parsed.path.split("/") if p]
    if parts and parts[0] == "s" and len(parts) > 1:
        parts = parts[1:]
    if not parts:
        return None
    name = parts[0]
    if name.lower() in RESERVED_PATHS or name.startswith("+") or not USERNAME_RE.match(name):
        return None
    return name


def extract_mentions(text: str | None, links: list[str] | None = None, *, exclude: str | None = None) -> list[str]:
    """Упоминания каналов/ботов: ``@username`` из текста и ``t.me/<username>`` из текста и ссылок.

    Возвращает уникальные username в нижнем регистре в порядке появления; ``exclude`` (сам канал) пропускается.
    """
    found: list[str] = []
    seen: set[str] = set()
    skip = (exclude or "").lower()

    def add(name: str | None) -> None:
        if not name:
            return
        low = name.lower()
        if low == skip or low in seen or low in RESERVED_PATHS:
            return
        seen.add(low)
        found.append(low)

    for m in MENTION_RE.finditer(text or ""):
        add(m.group(1))
    for m in TME_TEXT_RE.finditer(text or ""):
        add(m.group(1) if m.group(1).lower() not in RESERVED_PATHS else None)
    for link in links or ():
        add(username_from_tme_url(link))
    return found


def _bg_url(node: LexborNode) -> str | None:
    style = node.attributes.get("style") or ""
    m = _BG_URL_RE.search(style)
    if not m:
        return None
    url = m.group(2).strip()
    if url.startswith("//"):
        url = "https:" + url
    return url or None


def _text_with_breaks(node: LexborNode) -> str:
    html = _BR_RE.sub("\n", node.html or "")
    body = LexborHTMLParser(html).body if html else None
    text = body.text(deep=True) if body is not None else ""
    return text.replace("\r\n", "\n").strip()


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _inside(node: LexborNode, stop: LexborNode, classes: tuple[str, ...]) -> bool:
    """Узел лежит внутри элемента с одним из классов (поиск вверх до ``stop``)."""
    cur = node.parent
    while cur is not None and cur.mem_id != stop.mem_id:
        cls = (cur.attributes.get("class") or "").split()
        if any(c in cls for c in classes):
            return True
        cur = cur.parent
    return False


_NESTED = ("tgme_widget_message_reply", "tgme_widget_message_link_preview")


def _single_id(href: str) -> int | None:
    m = re.search(r"/(\d+)(?:\?|$)", href)
    return int(m.group(1)) if m else None


# --------------------------------------------------------------------------- сообщение


def parse_message(node: LexborNode) -> ParsedPost | None:
    """Разобрать один ``div.tgme_widget_message[data-post]``."""
    data_post = node.attributes.get("data-post") or ""
    if "/" not in data_post:
        return None
    username, _, mid = data_post.rpartition("/")
    if not mid.isdigit() or not username:
        return None
    message_id = int(mid)

    # текст — первый .tgme_widget_message_text, который не внутри ответа/превью ссылки
    text_node = None
    for cand in node.css(".tgme_widget_message_text"):
        if not _inside(cand, node, _NESTED):
            text_node = cand
            break
    text_raw = _text_with_breaks(text_node) if text_node is not None else ""

    # время публикации
    time_node = node.css_first(".tgme_widget_message_date time") or node.css_first("time[datetime]")
    published_at = _parse_dt(time_node.attributes.get("datetime") if time_node is not None else None)

    views_node = node.css_first(".tgme_widget_message_views")
    views = parse_views(views_node.text() if views_node is not None else None)

    meta = node.css_first(".tgme_widget_message_meta")
    edited = bool(meta is not None and "edited" in (meta.text() or "").lower())

    # ссылки: все href из текста, превью ссылки, кнопок, «переслано из»; без служебных ссылок на сам пост
    links: list[str] = []
    seen_links: set[str] = set()
    link_scopes: list[LexborNode] = []
    if text_node is not None:
        link_scopes.append(text_node)
    link_scopes.extend(node.css("a.tgme_widget_message_link_preview"))
    link_scopes.extend(node.css(".tgme_widget_message_inline_keyboard"))
    link_scopes.extend(node.css(".tgme_widget_message_forwarded_from"))
    for scope in link_scopes:
        anchors = [scope] if scope.tag == "a" else []
        anchors.extend(scope.css("a[href]"))
        for a in anchors:
            href = (a.attributes.get("href") or "").strip()
            if not href or href.startswith("#") or href.lower().startswith("javascript:"):
                continue
            if href.startswith("//"):
                href = "https:" + href
            if href not in seen_links:
                seen_links.add(href)
                links.append(href)

    forwarded_from = None
    fwd = node.css_first(".tgme_widget_message_forwarded_from_name")
    if fwd is not None:
        forwarded_from = username_from_tme_url(fwd.attributes.get("href") or "")

    # картинки
    image_urls: list[str] = []
    for sel in IMAGE_SELECTORS:
        for img in node.css(sel):
            if _inside(img, node, ("tgme_widget_message_reply",)):
                continue
            url = _bg_url(img)
            if url and url not in image_urls:
                image_urls.append(url)

    # альбом: ссылки ?single на элементы медиа-группы
    group_ids: list[int] = []
    if node.css_first(".tgme_widget_message_grouped_wrap") is not None:
        for a in node.css(".tgme_widget_message_grouped_wrap a[href]"):
            href = a.attributes.get("href") or ""
            if "single" in parse_qs(urlparse(href).query, keep_blank_values=True):
                sid = _single_id(href)
                if sid is not None and sid not in group_ids:
                    group_ids.append(sid)
        if message_id not in group_ids:
            group_ids.append(message_id)
        group_ids.sort()

    mentions = extract_mentions(text_raw, links, exclude=username)
    if forwarded_from and forwarded_from.lower() != username.lower() and forwarded_from.lower() not in mentions:
        mentions.append(forwarded_from.lower())

    return ParsedPost(
        username=username,
        message_id=message_id,
        published_at=published_at,
        text_raw=text_raw,
        html=node.html or "",
        views=views,
        links=links,
        mentions=mentions,
        image_urls=image_urls,
        media_group_ids=group_ids,
        edited=edited,
        forwarded_from=forwarded_from,
    )


# --------------------------------------------------------------------------- страница канала


def parse_channel_page(html: str) -> ChannelPage:
    """Разобрать ``t.me/s/<username>``: шапка + все сообщения (по возрастанию message_id)."""
    tree = LexborHTMLParser(html or "")
    posts: list[ParsedPost] = []
    seen: set[int] = set()
    for node in tree.css("div.tgme_widget_message[data-post]"):
        post = parse_message(node)
        if post is None or post.message_id in seen:
            continue
        seen.add(post.message_id)
        posts.append(post)
    posts.sort(key=lambda p: p.message_id)

    title = None
    title_node = tree.css_first(".tgme_channel_info_header_title")
    if title_node is not None:
        title = title_node.text(deep=True).strip() or None

    username = None
    uname_node = tree.css_first(".tgme_channel_info_header_username a")
    if uname_node is not None:
        username = username_from_tme_url(uname_node.attributes.get("href") or "")
    if username is None and posts:
        username = posts[0].username

    subscribers = None
    for counter in tree.css(".tgme_channel_info_counter"):
        ctype = counter.css_first(".counter_type")
        cval = counter.css_first(".counter_value")
        if ctype is not None and cval is not None and ctype.text().strip().lower().startswith("subscriber"):
            subscribers = parse_views(cval.text())
            break
    if subscribers is None:
        header = tree.css_first(".tgme_header_counter")
        if header is not None:
            subscribers = parse_views(header.text().lower().replace("subscribers", "").replace("subscriber", ""))

    before = None
    more = tree.css_first("a.tme_messages_more[data-before]")
    if more is not None and (more.attributes.get("data-before") or "").isdigit():
        before = int(more.attributes["data-before"])  # type: ignore[arg-type]

    return ChannelPage(username=username, title=title, subscribers=subscribers, posts=posts, before=before)


# --------------------------------------------------------------------------- embed


def parse_embed(html: str) -> EmbedResult:
    """Разобрать ответ ``t.me/<username>/<id>?embed=1``.

    * «Post not found» (``.tgme_widget_message_error``) → ``not_found``;
    * есть медиа-группа (``.tgme_widget_message_grouped_wrap``) → ``album`` (+ id элементов группы);
    * есть сообщение → ``found``;
    * иначе — :class:`EmbedParseError` (не считаем удалением то, что не смогли распознать).
    """
    tree = LexborHTMLParser(html or "")
    err = tree.css_first(".tgme_widget_message_error")
    if err is not None and "not found" in (err.text() or "").lower():
        return EmbedResult(status="not_found")
    node = tree.css_first("div.tgme_widget_message[data-post]")
    if node is None:
        raise EmbedParseError("Ответ embed не содержит сообщения и не является «Post not found»")
    post = parse_message(node)
    if post is None:
        raise EmbedParseError("Не удалось разобрать сообщение в ответе embed")
    if post.media_group_ids:
        return EmbedResult(status="album", post=post, media_group_ids=list(post.media_group_ids))
    return EmbedResult(status="found", post=post)
