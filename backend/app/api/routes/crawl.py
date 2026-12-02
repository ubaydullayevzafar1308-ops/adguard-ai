import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import and_
from sqlalchemy.orm import aliased
from sqlmodel import SQLModel, col, func, select

from app.api.deps import SessionDep, get_current_user
from app.api.routes.findings import evidence_response
from app.crawl import frontier
from app.models import Domain, Evidence, Finding, Frontier, Observation

router = APIRouter(
    prefix="/crawl", tags=["crawl"], dependencies=[Depends(get_current_user)]
)


class SeedsIn(SQLModel):
    channels: list[str]


class SeedsOut(SQLModel):
    added: int
    skipped: list[str]


class CrawlStats(SQLModel):
    sources_by_status: dict[str, int]
    sources_by_kind: dict[str, int]
    sources_by_origin: dict[str, int]
    sources_total: int
    sources_discovered: int
    observations: int
    ads: int
    ads_from_discovered: int
    ads_share_from_discovered: float | None
    domains: int
    unique_domains: int  # websites (hosts) in the frontier
    unique_channels: int  # Telegram channels in the frontier
    crawled: int  # sources downloaded at least once
    queued: int  # due sources never downloaded yet
    ads_by_type: dict[str, int]  # promo | product_page | aggregator
    findings_total: int
    findings_by_rule: dict[str, int]
    evidence_by_kind: dict[str, int]  # html | screenshot | image | video | audio
    ads_with_screenshot: int


class EvidenceBrief(SQLModel):
    id: uuid.UUID
    kind: str  # html | screenshot | image | video | audio
    sha256: str


class ObservationOut(SQLModel):
    id: uuid.UUID
    channel: str  # Telegram channel or website host
    source_kind: str  # tg_channel | url
    external_id: str
    url: str
    text: str
    published_at: datetime | None
    fetched_at: datetime
    is_ad: bool | None
    ad_type: str | None
    sphere: str | None
    matched: list[str]
    evidence: list[EvidenceBrief]  # file: GET /crawl/observations/{id}/evidence/{eid}


class ObservationsPublic(SQLModel):
    data: list[ObservationOut]
    count: int


class FrontierOut(SQLModel):
    id: uuid.UUID
    kind: str
    target: str
    status: str
    depth: int
    priority: float
    hits: int
    misses: int
    errors: int
    next_fetch_at: datetime
    last_seen_item: str | None
    source: str | None
    discovered_from: str | None


# Found by the system = anything that is not a seed (telegram, site, search).
_DISCOVERED = func.coalesce(Frontier.source, "seed") != "seed"
# Downloaded at least once: last_seen_item is a post number / content hash / geo / not_html,
# not an error or a robots.txt ban.
_CRAWLED = and_(
    col(Frontier.last_seen_item).is_not(None),
    col(Frontier.last_seen_item).not_like("error%"),
    col(Frontier.last_seen_item).not_like("http_%"),
    col(Frontier.last_seen_item) != "robots",
)


@router.post("/seeds", response_model=SeedsOut)
def add_seeds(session: SessionDep, body: SeedsIn) -> Any:
    added, skipped = 0, []
    for ch in body.channels:
        if frontier.add_seed(session, "tg_channel", ch):
            added += 1
        else:
            skipped.append(ch)
    session.commit()
    return SeedsOut(added=added, skipped=skipped)


@router.get("/stats", response_model=CrawlStats)
def stats(session: SessionDep) -> Any:
    by_status = frontier.count_by_status(session)
    discovered = session.exec(
        select(func.count()).select_from(Frontier).where(_DISCOVERED)
    ).one()
    observations = session.exec(select(func.count()).select_from(Observation)).one()
    ads = session.exec(
        select(func.count())
        .select_from(Observation)
        .where(col(Observation.is_ad).is_(True))
    ).one()
    ads_discovered = session.exec(
        select(func.count())
        .select_from(Observation)
        .join(Frontier, col(Frontier.id) == Observation.frontier_id)
        .where(col(Observation.is_ad).is_(True))
        .where(_DISCOVERED)
    ).one()
    domains = session.exec(select(func.count()).select_from(Domain)).one()
    by_rule = {
        str(k): int(v)
        for k, v in session.exec(
            select(Finding.rule_code, func.count()).group_by(col(Finding.rule_code))
        ).all()
    }
    return CrawlStats(
        sources_by_status=by_status,
        sources_by_kind=frontier.count_by_kind(session),
        sources_by_origin=frontier.count_by_origin(session),
        sources_total=sum(by_status.values()),
        sources_discovered=discovered,
        observations=observations,
        ads=ads,
        ads_from_discovered=ads_discovered,
        ads_share_from_discovered=round(ads_discovered / ads, 4) if ads else None,
        domains=domains,
        unique_domains=session.exec(
            select(func.count(func.distinct(Frontier.host))).where(
                Frontier.kind == "url"
            )
        ).one(),
        unique_channels=session.exec(
            select(func.count())
            .select_from(Frontier)
            .where(Frontier.kind == "tg_channel")
        ).one(),
        crawled=session.exec(
            select(func.count()).select_from(Frontier).where(_CRAWLED)
        ).one(),
        queued=session.exec(
            select(func.count())
            .select_from(Frontier)
            .where(col(Frontier.last_seen_item).is_(None))
            .where(col(Frontier.status).in_(frontier.DUE_STATUSES))
        ).one(),
        ads_by_type={
            str(k): int(v)
            for k, v in session.exec(
                select(Observation.ad_type, func.count())
                .where(col(Observation.is_ad).is_(True))
                .group_by(col(Observation.ad_type))
            ).all()
            if k
        },
        findings_total=sum(by_rule.values()),
        findings_by_rule=by_rule,
        evidence_by_kind={
            str(k): int(v)
            for k, v in session.exec(
                select(Evidence.kind, func.count()).group_by(col(Evidence.kind))
            ).all()
        },
        ads_with_screenshot=session.exec(
            select(func.count(func.distinct(Evidence.observation_id)))
            .join(Observation, col(Observation.id) == Evidence.observation_id)
            .where(Evidence.kind == "screenshot")
            .where(col(Observation.is_ad).is_(True))
        ).one(),
    )


@router.get("/observations", response_model=ObservationsPublic)
def observations(
    session: SessionDep,
    is_ad: bool | None = None,
    ad_type: str | None = None,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> Any:
    filters: list[Any] = []
    if is_ad is not None:
        filters.append(Observation.is_ad == is_ad)
    if ad_type:
        filters.append(Observation.ad_type == ad_type)
    count = session.exec(
        select(func.count()).select_from(Observation).where(*filters)
    ).one()
    stmt = (
        select(Observation, Frontier)
        .join(Frontier, col(Frontier.id) == Observation.frontier_id)
        .where(*filters)
        .order_by(
            col(Observation.fetched_at).desc(),
            col(Observation.published_at).desc(),
            col(Observation.id),
        )
        .offset(offset)
        .limit(limit)
    )
    rows = session.exec(stmt).all()
    evidence: dict[uuid.UUID, list[EvidenceBrief]] = {}
    if rows:
        for e in session.exec(
            select(Evidence)
            .where(col(Evidence.observation_id).in_([o.id for o, _ in rows]))
            .order_by(col(Evidence.created_at))
        ).all():
            evidence.setdefault(e.observation_id, []).append(
                EvidenceBrief(id=e.id, kind=e.kind, sha256=e.sha256)
            )
    data = [
        ObservationOut(
            **o.model_dump(),
            channel=src.target if src.kind == "tg_channel" else src.host,
            source_kind=src.kind,
            evidence=evidence.get(o.id, []),
        )
        for o, src in rows
    ]
    return ObservationsPublic(data=data, count=count)


@router.get(
    "/observations/{observation_id}/evidence/{evidence_id}",
    response_class=Response,
    responses={200: {"content": {"application/octet-stream": {}}}},
)
def observation_evidence(
    session: SessionDep, observation_id: uuid.UUID, evidence_id: uuid.UUID
) -> Response:
    """Stored file of an observation: screenshots / media inline, HTML as a download."""
    ev = session.get(Evidence, evidence_id)
    if ev is None or ev.observation_id != observation_id:
        raise HTTPException(status_code=404, detail="Evidence not found")
    return evidence_response(ev)


def _frontier_filters(status: str | None, kind: str | None) -> list[Any]:
    filters: list[Any] = []
    if status:
        filters.append(Frontier.status == status)
    if kind:
        filters.append(Frontier.kind == kind)
    return filters


@router.get("/frontier/count", response_model=int)
def count_frontier(
    session: SessionDep, status: str | None = None, kind: str | None = None
) -> Any:
    """Number of sources for the same filters as GET /frontier (for pagination)."""
    return session.exec(
        select(func.count())
        .select_from(Frontier)
        .where(*_frontier_filters(status, kind))
    ).one()


@router.get("/frontier", response_model=list[FrontierOut])
def list_frontier(
    session: SessionDep,
    status: str | None = None,
    kind: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> Any:
    parent = aliased(Frontier)
    stmt = (
        select(Frontier, parent.target)
        .outerjoin(parent, col(parent.id) == Frontier.discovered_from_id)
        .where(*_frontier_filters(status, kind))
    )
    stmt = (
        stmt.order_by(col(Frontier.hits).desc(), col(Frontier.created_at).desc())
        .offset(offset)
        .limit(min(limit, 1000))
    )
    return [
        FrontierOut(**f.model_dump(), discovered_from=src)
        for f, src in session.exec(stmt).all()
    ]
