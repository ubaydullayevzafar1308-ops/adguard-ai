"""Crawl frontier: which sources to fetch and when."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import case, func, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlmodel import Session, col, select

from app.collectors.tg_web import TG_HOST, norm_name
from app.core.config import settings
from app.models import Frontier

LEASE = timedelta(hours=2)
AD_INTERVAL = timedelta(hours=2)
NO_AD_INTERVAL = timedelta(hours=24)
ERROR_INTERVAL = timedelta(hours=1)
PROBATION_TTL = timedelta(days=7)
MAX_ERRORS = 3
DUE_STATUSES = ("active", "probation")


def _now() -> datetime:
    return datetime.now(UTC)


def normalize(kind: str, target: str) -> tuple[str, str] | None:
    """(target, host) or None if the target is not valid."""
    if kind == "tg_channel":
        name = norm_name(target)
        return (name, TG_HOST) if name else None
    target = target.strip().lower()
    if not target:
        return None
    if kind == "domain":
        target = target.removeprefix("www.")
        return target, target
    from urllib.parse import urlsplit

    host = (urlsplit(target).hostname or "").removeprefix("www.")
    return (target, host) if host else None


def pick_due(session: Session, n: int, kind: str = "tg_channel") -> list[uuid.UUID]:
    """Take up to n due sources and lease them (shift next_fetch_at) so nobody takes them twice."""
    now = _now()
    stmt = (
        select(Frontier)
        .where(Frontier.kind == kind)
        .where(col(Frontier.status).in_(DUE_STATUSES))
        .where(Frontier.next_fetch_at <= now)
        .order_by(col(Frontier.priority).desc(), col(Frontier.next_fetch_at))
        .limit(n)
        .with_for_update(skip_locked=True)
    )
    rows = list(session.exec(stmt).all())
    for f in rows:
        f.next_fetch_at = now + LEASE
        session.add(f)
    session.commit()
    return [f.id for f in rows]


def add_seed(session: Session, kind: str, target: str) -> bool:
    """Add a seed (depth 0, active, due now); an existing source becomes a seed. False if invalid."""
    norm = normalize(kind, target)
    if norm is None:
        return False
    target, host = norm
    stmt = (
        insert(Frontier)
        .values(
            id=uuid.uuid4(),
            kind=kind,
            target=target,
            host=host,
            priority=1.0,
            next_fetch_at=_now(),
            depth=0,
            hits=0,
            misses=0,
            errors=0,
            status="active",
            source="seed",
            created_at=_now(),
        )  # fmt: skip
        .on_conflict_do_update(
            constraint="uq_frontier_kind_target",
            set_={
                "depth": 0,
                "discovered_from_id": None,
                "status": "active",
                "source": "seed",
            },
        )
    )
    session.exec(stmt)
    return True


def add_discovered(
    session: Session,
    kind: str,
    target: str,
    parent: uuid.UUID | None,
    depth: int,
    source: str = "telegram",
) -> bool:
    """Add a source found by the system (status=probation). True if it is new."""
    if depth > settings.MAX_DISCOVERY_DEPTH:
        return False
    norm = normalize(kind, target)
    if norm is None:
        return False
    target, host = norm
    stmt = (
        insert(Frontier)
        .values(
            id=uuid.uuid4(),
            kind=kind,
            target=target,
            host=host,
            priority=1.0 / (depth + 1),
            next_fetch_at=_now(),
            depth=depth,
            discovered_from_id=parent,
            hits=0,
            misses=0,
            errors=0,
            status="probation",
            source=source,
            created_at=_now(),
        )  # fmt: skip
        .on_conflict_do_nothing(constraint="uq_frontier_kind_target")
        .returning(col(Frontier.id))
    )
    return session.exec(stmt).first() is not None


def record_result(
    session: Session, frontier_id: uuid.UUID, found_ads: bool, error: bool = False
) -> Frontier | None:
    f = session.get(Frontier, frontier_id)
    if f is None:
        return None
    now = _now()
    if error:
        f.errors += 1
        f.next_fetch_at = now + ERROR_INTERVAL
        if f.errors >= MAX_ERRORS:
            f.status = "paused"
    else:
        f.errors = 0
        if found_ads:
            f.hits += 1
            f.next_fetch_at = now + AD_INTERVAL
            if f.status == "probation":
                f.status = "active"
        else:
            f.misses += 1
            f.next_fetch_at = now + NO_AD_INTERVAL
            created = (
                f.created_at
                if f.created_at.tzinfo
                else f.created_at.replace(tzinfo=UTC)
            )
            if (
                f.status == "probation"
                and f.hits == 0
                and now - created >= PROBATION_TTL
            ):
                f.status = "paused"
    session.add(f)
    return f


def pause(session: Session, frontier_id: uuid.UUID) -> None:
    session.execute(
        update(Frontier).where(col(Frontier.id) == frontier_id).values(status="paused")
    )


def count_by_status(session: Session) -> dict[str, int]:
    rows = session.exec(
        select(Frontier.status, func.count()).group_by(Frontier.status)
    ).all()
    return dict(rows)


def count_by_kind(session: Session) -> dict[str, int]:
    rows = session.exec(
        select(Frontier.kind, func.count()).group_by(Frontier.kind)
    ).all()
    return dict(rows)


def count_by_origin(session: Session) -> dict[str, int]:
    """seed | telegram | site | search (search:<query> grouped together)."""
    origin = func.coalesce(func.split_part(Frontier.source, ":", 1), "seed")
    rows = session.exec(select(origin, func.count()).group_by(origin)).all()
    return {str(k): int(v) for k, v in rows}


# --------------------------------------------------------------------------- URLs

URL_LEASE = timedelta(minutes=30)
AD_REFETCH = timedelta(hours=24)
REFETCH = timedelta(days=7)
URL_ERROR_RETRY = timedelta(hours=24)
URL_DUE_SCAN = 2000


def add_url(
    session: Session,
    url: str,
    *,
    parent: uuid.UUID | None,
    depth: int,
    priority: float,
    status: str = "active",
    source: str,
) -> bool:
    """Add a web page to the frontier (kind=url). True if it is new.

    An existing URL keeps its row; an `active` add raises its priority and wakes a
    probation row up.
    """
    from app.collectors.site_web import host_key

    host = host_key(url)
    if host is None:
        return False
    stmt = insert(Frontier).values(
        id=uuid.uuid4(), kind="url", target=url, host=host, priority=priority,
        next_fetch_at=_now(), depth=depth, discovered_from_id=parent, hits=0,
        misses=0, errors=0, status=status, source=source, created_at=_now(),
    )  # fmt: skip
    if status == "active":
        excluded = stmt.excluded
        stmt = stmt.on_conflict_do_update(
            constraint="uq_frontier_kind_target",
            set_={
                "priority": func.greatest(Frontier.priority, excluded.priority),
                "status": case(
                    (col(Frontier.status) == "probation", "active"),
                    else_=Frontier.status,
                ),
            },
        )
    else:
        stmt = stmt.on_conflict_do_nothing(constraint="uq_frontier_kind_target")
    # xmax = 0 only for a freshly inserted row
    row = session.exec(stmt.returning(text("(xmax = 0) AS inserted"))).first()
    return bool(row and row[0])


def skip_host(session: Session, host: str, reason: str) -> int:
    """Mark every not yet skipped URL of `host` as skipped."""
    result = session.execute(
        update(Frontier)
        .where(col(Frontier.kind) == "url", col(Frontier.host) == host)
        .where(col(Frontier.status) != "skipped")
        .values(status="skipped", last_seen_item=reason)
    )
    return int(result.rowcount or 0)  # type: ignore[attr-defined]


def block_host(session: Session, host: str) -> int:
    """403 for our crawler and for the headless browser: stop crawling the host."""
    result = session.execute(
        update(Frontier)
        .where(col(Frontier.kind) == "url", col(Frontier.host) == host)
        .where(col(Frontier.status) != "blocked")
        .values(status="blocked", last_seen_item="http_403")
    )
    return int(result.rowcount or 0)  # type: ignore[attr-defined]


def defer_url(session: Session, frontier_id: uuid.UUID, delay: timedelta) -> None:
    """Keep a URL out of pick_due_urls while another queue (browser) handles it."""
    f = session.get(Frontier, frontier_id)
    if f is not None:
        f.next_fetch_at = _now() + delay
        session.add(f)


def restore_geo_host(session: Session, host: str) -> int:
    """The host has an Uzbek page: re-queue its URLs skipped by the geo filter."""
    result = session.execute(
        update(Frontier)
        .where(col(Frontier.kind) == "url", col(Frontier.host) == host)
        .where(col(Frontier.status) == "skipped", col(Frontier.last_seen_item) == "geo")
        .values(status="active", last_seen_item=None, errors=0, next_fetch_at=_now())
    )
    return int(result.rowcount or 0)  # type: ignore[attr-defined]


def host_has_pages(session: Session, host: str) -> bool:
    """At least one stored page of the host (for non-.uz hosts: passed the geo filter)."""
    from app.models import Observation

    return (
        session.exec(
            select(Observation.id)
            .join(Frontier, col(Frontier.id) == Observation.frontier_id)
            .where(Frontier.kind == "url", Frontier.host == host)
            .limit(1)
        ).first()
        is not None
    )


def host_url_count(session: Session, host: str) -> int:
    return session.exec(
        select(func.count())
        .select_from(Frontier)
        .where(Frontier.kind == "url", Frontier.host == host)
    ).one()


def pick_due_urls(
    session: Session, max_hosts: int, per_host: int
) -> dict[str, list[tuple[uuid.UUID, str, int]]]:
    """Up to `max_hosts` hosts with up to `per_host` due URLs each, leased.

    {host: [(id, url, depth)]}, best priority first.
    """
    now = _now()
    rows = session.exec(
        select(Frontier)
        .where(Frontier.kind == "url")
        .where(col(Frontier.status).in_(DUE_STATUSES))
        .where(Frontier.next_fetch_at <= now)
        .order_by(col(Frontier.priority).desc(), col(Frontier.next_fetch_at))
        .limit(URL_DUE_SCAN)
        .with_for_update(skip_locked=True)
    ).all()
    jobs: dict[str, list[tuple[uuid.UUID, str, int]]] = {}
    for f in rows:
        items = jobs.get(f.host)
        if items is None:
            if len(jobs) >= max_hosts:
                continue
            items = jobs[f.host] = []
        if len(items) >= per_host:
            continue
        items.append((f.id, f.target, f.depth))
        f.next_fetch_at = now + URL_LEASE
        session.add(f)
    session.commit()
    return jobs


def record_url_result(
    session: Session,
    frontier_id: uuid.UUID,
    status: str,
    *,
    is_ad: bool = False,
    content_hash: str | None = None,
) -> None:
    """status: ok | robots | not_html | http_<code> | error."""
    f = session.get(Frontier, frontier_id)
    if f is None:
        return
    now = _now()
    if status == "ok":
        f.errors = 0
        f.last_seen_item = (content_hash or "")[:64] or f.last_seen_item
        if is_ad:
            f.hits += 1
            f.status = "active"
            f.next_fetch_at = now + AD_REFETCH
        else:
            f.misses += 1
            f.next_fetch_at = now + REFETCH
    elif status in ("robots", "not_html", "http_404", "http_410", "geo"):
        f.status = "skipped"
        f.last_seen_item = status
    else:
        f.errors += 1
        f.last_seen_item = status
        f.next_fetch_at = now + URL_ERROR_RETRY
        if f.errors >= MAX_ERRORS:
            f.status = "paused"
    session.add(f)
