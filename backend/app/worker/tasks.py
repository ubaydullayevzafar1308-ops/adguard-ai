# mypy: disable-error-code="untyped-decorator,no-untyped-def"
import asyncio
import hashlib
import time
import uuid
from datetime import datetime, timedelta
from urllib.parse import urlsplit

import httpx
from celery.utils.log import get_task_logger
from sqlalchemy.dialects.postgresql import insert
from sqlmodel import Session, col, select

from app.collectors import browser, site_web, tg_web
from app.core.config import settings
from app.core.db import engine
from app.crawl import frontier
from app.crawl.ratelimit import RateLimited, get_redis
from app.detect.ad_type import classify_ad_type
from app.detect.detector import detect
from app.models import Domain, Evidence, Frontier, Observation
from app.rules.findings import create_findings
from app.search import searx
from app.storage.evidence import put_bytes
from app.worker import capture
from app.worker.celery_app import celery_app

logger = get_task_logger(__name__)

HISTORY_PAGES = 3
TG_QUEUE = "tg"
WEB_QUEUE = "web"
BROWSER_QUEUE = "browser"
MEDIA_QUEUE = "media"
BROWSER_DEFER = timedelta(hours=2)  # URL waits for the browser queue
SCREENSHOT_BATCH = 8
SITE_HOSTS = site_web.CONCURRENCY
SITE_PER_HOST = 5
AD_LINK_PRIORITY = 10.0
SEARCH_PRIORITY = 5.0
SEARCH_PRIORITY_FOREIGN = 2.0  # search results outside .uz go after Uzbek sites
EXTERNAL_ROOT_PRIORITY = 0.5


@celery_app.task
def schedule_due() -> int:
    """Queue crawls for due sources; keeps the tg queue no longer than SCHEDULE_BATCH."""
    backlog = int(get_redis().llen(TG_QUEUE))
    n = settings.SCHEDULE_BATCH - backlog
    if n <= 0:
        logger.info("schedule_due: backlog %d, skip", backlog)
        return 0
    with Session(engine) as session:
        ids = frontier.pick_due(session, n)
    for fid in ids:
        crawl_tg_channel.apply_async(args=[str(fid)], queue=TG_QUEUE)
    logger.info("schedule_due: queued %d (backlog was %d)", len(ids), backlog)
    return len(ids)


def _fetch_pages(
    client: httpx.Client, name: str, pages: int
) -> tuple[list[tuple[tg_web.Post, str]], bool]:
    """([(post, raw_key)], has_preview). HTML of every page goes to MinIO."""
    seen: dict[int, tuple[tg_web.Post, str]] = {}
    before: int | None = None
    for _ in range(pages):
        status, html = tg_web.fetch(name, before, client=client)
        if status in (301, 302, 404):
            return list(seen.values()), bool(seen)
        if status >= 400:
            raise httpx.HTTPStatusError(
                f"HTTP {status}", request=httpx.Request("GET", tg_web.page_url(name, before)),
                response=httpx.Response(status),
            )  # fmt: skip
        raw_key, _ = put_bytes(html.encode("utf-8"), "html", "html")
        page = [p for p in tg_web.parse(html, name) if p.num not in seen]
        if not page:
            break
        for p in page:
            seen[p.num] = (p, raw_key)
        before = min(p.num for p in page)
        if before <= 1:
            break
    return list(seen.values()), True


def _parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _upsert_domain(
    session: Session,
    domain: str,
    observation_id: uuid.UUID | None,
    source: str = "telegram",
) -> None:
    stmt = insert(Domain).values(
        domain=domain, source=source, first_seen_observation_id=observation_id,
        count=1, created_at=datetime.now().astimezone(),
    )  # fmt: skip
    stmt = stmt.on_conflict_do_update(
        index_elements=["domain"], set_={"count": Domain.count + 1}
    )
    session.exec(stmt)


def _crawl(session: Session, f: Frontier, client: httpx.Client) -> str:
    name = f.target
    raw_last = f.last_seen_item or ""
    last_seen = int(raw_last) if raw_last.isdigit() else 0
    first_visit = f.last_seen_item is None
    fetched, has_preview = _fetch_pages(
        client, name, HISTORY_PAGES if first_visit else 1
    )
    if not has_preview:
        frontier.pause(session, f.id)
        session.commit()
        return "no web preview -> paused"

    posts = sorted((x for x in fetched if x[0].num > last_seen), key=lambda x: x[0].num)
    ads = new_obs = new_channels = findings = new_urls = 0
    media_jobs: list[tuple[str, list[dict[str, object]]]] = []
    for p, raw_key in posts:
        is_ad, sphere, matched = detect(p.text, p.links)
        content_hash = hashlib.sha256(p.text.encode("utf-8")).hexdigest()
        obs_id = session.exec(
            insert(Observation)
            .values(
                id=uuid.uuid4(),
                frontier_id=f.id,
                external_id=f"{name}/{p.num}",
                url=f"https://t.me/{name}/{p.num}",
                text=p.text,
                published_at=_parse_date(p.date),
                fetched_at=datetime.now().astimezone(),
                content_hash=content_hash,
                raw_key=raw_key,
                links=p.links,
                forwarded_from=p.fwd,
                is_ad=is_ad,
                ad_type=classify_ad_type("tg_channel", "", p.text) if is_ad else None,
                sphere=sphere,
                matched=matched,
            )  # fmt: skip
            .on_conflict_do_nothing(constraint="uq_observation_version")
            .returning(col(Observation.id))
        ).first()
        channels, domains = tg_web.extract_discovery(p)
        for other in channels - {name}:
            new_channels += frontier.add_discovered(
                session, "tg_channel", other, f.id, f.depth + 1
            )
        if obs_id is None:
            continue
        obs_id = obs_id[0]
        new_obs += 1
        session.add(
            Evidence(
                observation_id=obs_id,
                kind="html",
                storage_key=raw_key,
                sha256=raw_key.rsplit("/", 1)[-1].split(".", 1)[0],
            )
        )
        if is_ad:
            ads += 1
            if p.media:
                media_jobs.append((str(obs_id), p.media))
            try:
                with session.begin_nested():
                    stored = create_findings(
                        session, obs_id, p.text, site=name,
                        url=f"https://t.me/{name}/{p.num}",
                    )  # fmt: skip
                    findings += sum(x.new for x in stored)
            except Exception:
                logger.exception("%s/%s: rule engine failed", name, p.num)
            for d in domains:
                if not tg_web.is_social(d):
                    _upsert_domain(session, d, obs_id)
            # Links from the ad go straight to the site crawler.
            for url in site_web.filter_links(p.links):
                new_urls += frontier.add_url(
                    session, url, parent=f.id, depth=0, priority=AD_LINK_PRIORITY,
                    status="active", source="telegram",
                )  # fmt: skip

    if posts:
        f.last_seen_item = str(max(p.num for p, _ in posts))
    elif first_visit:
        f.last_seen_item = str(last_seen)
    session.add(f)
    frontier.record_result(session, f.id, found_ads=ads > 0)
    session.commit()
    # after commit: the media task needs the observation row
    for obs_key, media in media_jobs:
        download_tg_media.apply_async(args=[obs_key, media], queue=MEDIA_QUEUE)
    history = " (with history)" if first_visit else ""
    return (
        f"new posts {len(posts)}{history}, observations {new_obs}, ads {ads}, "
        f"findings {findings}, new channels {new_channels}, new urls {new_urls}, "
        f"media posts {len(media_jobs)}"
    )


@celery_app.task(bind=True, max_retries=5)
def crawl_tg_channel(self, frontier_id: str) -> str:
    fid = uuid.UUID(frontier_id)
    with Session(engine) as session:
        f = session.get(Frontier, fid)
        if f is None or f.kind != "tg_channel" or f.status not in frontier.DUE_STATUSES:
            return "skip"
        label = f"{f.target} (depth {f.depth})"
        try:
            with httpx.Client(
                timeout=tg_web.TIMEOUT,
                headers={"User-Agent": tg_web.USER_AGENT},
                follow_redirects=False,
            ) as client:
                result = _crawl(session, f, client)
        except RateLimited as e:
            session.rollback()
            logger.warning("%s: rate limited, retry later: %s", label, e)
            raise self.retry(countdown=60, exc=e)
        except Exception as e:
            session.rollback()
            logger.exception("%s: error: %s", label, e)
            frontier.record_result(session, fid, found_ads=False, error=True)
            session.commit()
            return f"error: {e}"
    logger.info("%s: %s", label, result)
    return result


# --------------------------------------------------------------------------- sites


def _host_is_dup(session: Session, host: str, url: str, content_hash: str) -> bool:
    """Same text already seen on another URL of this host (menus, mirrors)."""
    return (
        session.exec(
            select(Observation.id)
            .join(Frontier, col(Frontier.id) == Observation.frontier_id)
            .where(Frontier.host == host)
            .where(Observation.content_hash == content_hash)
            .where(Observation.external_id != url)
            .limit(1)
        ).first()
        is not None
    )


def _skip_foreign(session: Session, f: Frontier, fid: uuid.UUID) -> None:
    """Page outside .uz without Uzbek signs: skip it; .ru/.by/.kz -> the whole host."""
    frontier.record_url_result(session, fid, "geo")
    if f.host.endswith(site_web.FOREIGN_TLDS):
        frontier.skip_host(session, f.host, "geo")


def _save_site_result(session: Session, r: site_web.FetchResult) -> dict[str, int]:
    """Store one fetched page; returns counters."""
    stats = {"pages": 0, "observations": 0, "ads": 0, "findings": 0, "urls": 0,
             "domains": 0, "geo_skipped": 0, "geo_restored": 0}  # fmt: skip
    fid = uuid.UUID(r.frontier_id)
    f = session.get(Frontier, fid)
    if f is None:
        return stats
    page = r.page
    if r.status != "ok" or page is None:
        status = f"error:{r.error}"[:255] if r.status == "error" else r.status
        frontier.record_url_result(session, fid, status)
        return stats
    stats["pages"] = 1
    if not f.host.endswith(".uz"):
        if len(page.uz_signals) >= site_web.MIN_UZ_SIGNALS:
            # an Uzbek page approves the whole domain: bring back skipped pages
            stats["geo_restored"] = frontier.restore_geo_host(session, f.host)
        elif not frontier.host_has_pages(session, f.host):
            _skip_foreign(session, f, fid)
            stats["geo_skipped"] = 1
            return stats
    content_hash = hashlib.sha256(page.main_text.encode("utf-8")).hexdigest()
    if _host_is_dup(session, f.host, r.url, content_hash):
        frontier.record_url_result(session, fid, "ok", content_hash=content_hash)
        return stats

    raw_key, sha256 = put_bytes(page.html.encode("utf-8"), "html", "html")
    obs_row = session.exec(
        insert(Observation)
        .values(
            id=uuid.uuid4(),
            frontier_id=fid,
            external_id=r.url[:512],
            url=page.final_url[:2048],
            text=page.main_text,
            published_at=None,
            fetched_at=datetime.now().astimezone(),
            content_hash=content_hash,
            raw_key=raw_key,
            links=list(page.anchors),
            forwarded_from=None,
            is_ad=page.is_ad,
            ad_type=(
                classify_ad_type("url", page.final_url, page.main_text)
                if page.is_ad
                else None
            ),
            sphere=page.sphere,
            matched=page.matched,
        )  # fmt: skip
        .on_conflict_do_nothing(constraint="uq_observation_version")
        .returning(col(Observation.id))
    ).first()
    if obs_row is not None:
        obs_id = obs_row[0]
        stats["observations"] = 1
        session.add(
            Evidence(
                observation_id=obs_id, kind="html", storage_key=raw_key, sha256=sha256
            )  # fmt: skip
        )
        if page.is_ad:
            stats["ads"] = 1
            try:
                with session.begin_nested():
                    stored = create_findings(
                        session, obs_id, page.main_text, site=f.host,
                        url=page.final_url,
                    )  # fmt: skip
                    stats["findings"] = sum(x.new for x in stored)
            except Exception:
                logger.exception("%s: rule engine failed", r.url)

    internal = {f.host, site_web.host_key(page.final_url)}
    budget = site_web.MAX_PAGES_PER_DOMAIN - frontier.host_url_count(session, f.host)
    # Links with priority words first, so they win the 30-page budget.
    links = sorted(
        page.anchors.items(), key=lambda kv: not site_web.has_priority_word(kv[0])
    )
    for link, anchor in links:
        d = site_web.host_key(link)
        if d is None:
            continue
        if d in internal:
            depth = r.depth + 1
            if (
                budget <= 0
                or depth > site_web.MAX_DEPTH
                or len(link) > 2048
                or site_web.SKIP_EXT.search(urlsplit(link).path)
            ):
                continue
            if frontier.add_url(
                session, link, parent=fid, depth=depth,
                priority=site_web.url_priority(link, depth), status="active",
                source="site",
            ):  # fmt: skip
                budget -= 1
                stats["urls"] += 1
        elif not site_web.is_excluded(d) and (
            d.endswith(".uz") or site_web.looks_uz_ru(anchor)
        ):
            _upsert_domain(session, d, obs_row[0] if obs_row else None, "site")
            stats["domains"] += frontier.add_url(
                session, site_web.root_url(d), parent=fid, depth=0,
                priority=EXTERNAL_ROOT_PRIORITY, status="probation", source="site",
            )  # fmt: skip
    frontier.record_url_result(
        session, fid, "ok", is_ad=page.is_ad, content_hash=content_hash
    )
    return stats


@celery_app.task
def crawl_site_batch() -> str:
    """Take due URLs of up to 10 hosts, fetch them (asyncio) and store the pages."""
    with Session(engine) as session:
        picked = frontier.pick_due_urls(session, SITE_HOSTS, SITE_PER_HOST)
    if not picked:
        return "nothing due"
    jobs = [
        site_web.HostJob(host, [(str(i), url, depth) for i, url, depth in items])
        for host, items in picked.items()
    ]
    results = asyncio.run(site_web.crawl_hosts(jobs))
    total: dict[str, int] = {}
    statuses: dict[str, int] = {}
    js = [r for r in results if site_web.needs_browser(r.status, r.page)]
    if js:
        with Session(engine) as session:
            for r in js:
                frontier.defer_url(session, uuid.UUID(r.frontier_id), BROWSER_DEFER)
            session.commit()
        render_js_batch.apply_async(
            args=[[[r.frontier_id, r.url, r.depth, r.status] for r in js]],
            queue=BROWSER_QUEUE,
        )
        statuses["to_browser"] = len(js)
    js_ids = {r.frontier_id for r in js}
    with Session(engine) as session:
        for r in results:
            if r.frontier_id in js_ids:
                continue
            statuses[r.status] = statuses.get(r.status, 0) + 1
            for k, v in _save_or_record(session, r).items():
                total[k] = total.get(k, 0) + v
    summary = f"hosts {len(jobs)}, urls {len(results)}, statuses {statuses}, {total}"
    logger.info("crawl_site_batch: %s", summary)
    return summary


# --------------------------------------------------------------------------- browser


def _save_or_record(session: Session, r: site_web.FetchResult) -> dict[str, int]:
    try:
        stats = _save_site_result(session, r)
        session.commit()
        return stats
    except Exception:
        session.rollback()
        logger.exception("%s: save failed", r.url)
        frontier.record_url_result(session, uuid.UUID(r.frontier_id), "error")
        session.commit()
        return {}


@celery_app.task(bind=True, max_retries=3)
def render_js_batch(self, items: list[list[object]]) -> str:
    """Re-open pages in headless Chromium: [[frontier_id, url, depth, httpx_status]].

    Browser 403 after an httpx 403 -> the whole host is blocked.
    """
    with browser.browser_lock(wait=60) as got:
        if not got:
            raise self.retry(countdown=120)
        rendered = browser.render_pages([(str(i[0]), str(i[1])) for i in items])
    meta = {str(i[0]): (int(i[2]), str(i[3])) for i in items}  # type: ignore[call-overload]
    counts: dict[str, int] = {}
    with Session(engine) as session:
        for res in rendered:
            depth, httpx_status = meta[res.key]
            fid = uuid.UUID(res.key)
            if res.status == "ok":
                try:
                    page = site_web.build_page(res.url, res.final_url, res.html)
                except Exception as e:
                    res.status, res.error = "error", repr(e)[:200]
                else:
                    r = site_web.FetchResult(res.key, res.url, depth, "ok", page=page)
                    for k, v in _save_or_record(session, r).items():
                        counts[k] = counts.get(k, 0) + v
                    counts["rendered"] = counts.get("rendered", 0) + 1
                    continue
            if res.status == "http_403" and httpx_status == "http_403":
                f = session.get(Frontier, fid)
                if f is not None:
                    counts["blocked_urls"] = counts.get("blocked_urls", 0) + (
                        frontier.block_host(session, f.host)
                    )
                    counts["blocked_hosts"] = counts.get("blocked_hosts", 0) + 1
            else:
                status = (
                    f"error:browser {res.error}"[:255]
                    if res.status == "error"
                    else res.status
                )
                frontier.record_url_result(session, fid, status)
                counts["failed"] = counts.get("failed", 0) + 1
            session.commit()
    summary = f"pages {len(items)}, {counts}"
    logger.info("render_js_batch: %s", summary)
    return summary


@celery_app.task
def screenshot_batch(limit: int = SCREENSHOT_BATCH) -> str:
    """Screenshots of ads that have none yet (page of the site or the Telegram post)."""
    with browser.browser_lock(wait=30) as got:
        if not got:
            return "browser busy"
        with Session(engine) as session:
            stats = capture.take_screenshots(session, limit)
    summary = f"screenshots {dict(stats)}" if stats else "nothing to screenshot"
    logger.info("screenshot_batch: %s", summary)
    return summary


# --------------------------------------------------------------------------- media


@celery_app.task(bind=True, max_retries=3)
def download_tg_media(
    self, observation_id: str, media: list[dict[str, object]] | None = None
) -> str:
    """Images, video (<= 5 min, <= 100 MB) and voice of a Telegram ad -> MinIO + Evidence.

    `media` comes from the crawl (fresh CDN URLs); None -> read the post from t.me/s.
    """
    oid = uuid.UUID(observation_id)
    with Session(engine) as session:
        obs = session.get(Observation, oid)
        if obs is None:
            return "skip"
        label = obs.external_id
        if media is None:
            channel, _, num = label.rpartition("/")
            try:
                found = capture.fetch_post_media(channel, int(num))
            except RateLimited as e:
                raise self.retry(countdown=60, exc=e)
            if found is None:
                return "no web preview"
            media = found
        stats = capture.save_media(session, oid, media)
    logger.info("download_tg_media %s: %s", label, dict(stats))
    return f"{label}: {dict(stats)}"


# --------------------------------------------------------------------------- search


@celery_app.task
def search_queries() -> str:
    """Run every query from app/search/queries.yaml through SearXNG; URLs -> frontier."""
    queries = searx.load_queries()
    found = new_urls = failed = 0
    with httpx.Client(timeout=searx.TIMEOUT) as client, Session(engine) as session:
        for i, query in enumerate(queries):
            if i:
                time.sleep(searx.PAUSE_SEC)
            try:
                urls = searx.parse_results(searx.search(client, query))
            except Exception as e:
                failed += 1
                logger.warning("search %r failed: %s", query["q"], e)
                continue
            source = f"search:{query['q']}"[:255]
            added = 0
            for url in urls:
                d = site_web.host_key(url)
                if d is None:
                    continue
                added += frontier.add_url(
                    session, url, parent=None, depth=0,
                    priority=SEARCH_PRIORITY if d.endswith(".uz") else SEARCH_PRIORITY_FOREIGN,
                    status="active", source=source,
                )  # fmt: skip
                _upsert_domain(session, d, None, "search")
            session.commit()
            found += len(urls)
            new_urls += added
            logger.info("search %r: %d urls, %d new", query["q"], len(urls), added)
    summary = f"queries {len(queries)}, failed {failed}, urls {found}, new in frontier {new_urls}"
    logger.info("search_queries: %s", summary)
    return summary
