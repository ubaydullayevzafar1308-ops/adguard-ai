"""Screenshots of ads and Telegram media -> MinIO + Evidence (used by tasks and scripts)."""

import logging
import uuid
from collections import Counter
from typing import Any

import httpx
from sqlmodel import Session, col, exists, select

from app.collectors import browser, tg_media, tg_web
from app.crawl.ratelimit import get_redis
from app.models import Evidence, Frontier, Observation
from app.storage.evidence import put_bytes

logger = logging.getLogger(__name__)

TG_SELECTOR = ".tgme_widget_message"
FAIL_TTL = 24 * 3600  # a failed screenshot is retried after a day
MEDIA_KINDS = ("image", "video", "audio")


def _fail_key(obs_id: str) -> str:
    return f"shot:fail:{obs_id}"


def pending_screenshots(
    session: Session, limit: int
) -> list[tuple[str, str, str | None]]:
    """Ads without a screenshot: [(observation id, url to open, css selector)]."""
    has_shot = (
        exists()
        .where(col(Evidence.observation_id) == Observation.id)
        .where(col(Evidence.kind) == "screenshot")
    )
    rows = session.exec(
        select(Observation.id, Observation.url, Observation.external_id, Frontier.kind)
        .join(Frontier, col(Frontier.id) == Observation.frontier_id)
        .where(col(Observation.is_ad).is_(True))
        .where(~has_shot)
        .order_by(col(Observation.fetched_at).desc())
        .limit(limit * 5)
    ).all()
    r = get_redis()
    out: list[tuple[str, str, str | None]] = []
    for oid, url, external_id, kind in rows:
        if r.exists(_fail_key(str(oid))):
            continue
        if kind == "tg_channel":
            channel, _, num = external_id.rpartition("/")
            if not num.isdigit():
                continue
            out.append((str(oid), tg_web.embed_url(channel, int(num)), TG_SELECTOR))
        else:
            out.append((str(oid), url, None))
        if len(out) >= limit:
            break
    return out


def take_screenshots(session: Session, limit: int) -> Counter[str]:
    """Screenshot up to `limit` ads (caller holds browser.browser_lock)."""
    stats: Counter[str] = Counter()
    items = pending_screenshots(session, limit)
    if not items:
        return stats
    r = get_redis()
    for shot in browser.screenshot_pages(items):
        if shot.status != "ok" or not shot.data:
            r.set(_fail_key(shot.key), shot.error or shot.status, ex=FAIL_TTL)
            stats["failed"] += 1
            logger.info(
                "screenshot %s failed: %s %s", shot.url, shot.status, shot.error
            )
            continue
        key, sha256 = put_bytes(shot.data, "screenshot", "jpg")
        try:
            session.add(
                Evidence(
                    observation_id=uuid.UUID(shot.key),
                    kind="screenshot",
                    storage_key=key,
                    sha256=sha256,
                )  # fmt: skip
            )
            session.commit()
            stats["ok"] += 1
        except Exception:  # observation deleted meanwhile
            session.rollback()
            stats["failed"] += 1
    return stats


def fetch_post_media(channel: str, num: int) -> list[dict[str, Any]] | None:
    """Fresh media URLs of one post from t.me/s (None: no web preview)."""
    status, html = tg_web.fetch(channel, before=num + 1)
    if status != 200:
        return None
    for p in tg_web.parse(html, channel):
        if p.num == num:
            return p.media
    return []


def save_media(
    session: Session, obs_id: uuid.UUID, media: list[dict[str, Any]]
) -> Counter[str]:
    """Download the post's media and store it as Evidence(kind=image|video|audio)."""
    stats: Counter[str] = Counter()
    known = set(
        session.exec(
            select(Evidence.sha256).where(Evidence.observation_id == obs_id)
        ).all()
    )
    with tg_media.make_client() as client:
        for item in media:
            reason = tg_media.wanted(item)
            if reason:
                stats[f"skip_{reason}"] += 1
                continue
            try:
                data, ext = tg_media.download(client, item)
            except tg_media.TooLarge:
                stats["skip_too_big"] += 1
                continue
            except httpx.HTTPError as e:
                stats["error"] += 1
                logger.info("media %s: %s", item["url"][:80], e)
                continue
            key, sha256 = put_bytes(data, item["kind"], ext)
            if sha256 in known:
                stats["dup"] += 1
                continue
            known.add(sha256)
            session.add(
                Evidence(
                    observation_id=obs_id,
                    kind=item["kind"],
                    storage_key=key,
                    sha256=sha256,
                )  # fmt: skip
            )
            stats[item["kind"]] += 1
    session.commit()
    return stats


def pending_media(session: Session) -> list[tuple[uuid.UUID, str]]:
    """Telegram ads without any media evidence: [(observation id, 'channel/num')]."""
    has_media = (
        exists()
        .where(col(Evidence.observation_id) == Observation.id)
        .where(col(Evidence.kind).in_(MEDIA_KINDS))
    )
    return [
        (oid, ext)
        for oid, ext in session.exec(
            select(Observation.id, Observation.external_id)
            .join(Frontier, col(Frontier.id) == Observation.frontier_id)
            .where(Frontier.kind == "tg_channel")
            .where(col(Observation.is_ad).is_(True))
            .where(~has_media)
            .order_by(col(Observation.fetched_at).desc())
        ).all()
    ]
