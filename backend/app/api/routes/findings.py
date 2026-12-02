import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import aliased
from sqlmodel import SQLModel, col, func, select

from app.api.deps import SessionDep, get_current_user
from app.models import Evidence, Finding, Frontier, Observation
from app.rules.engine import get_rule, get_rules
from app.storage.evidence import CONTENT_TYPES, get_bytes

router = APIRouter(
    prefix="/findings", tags=["findings"], dependencies=[Depends(get_current_user)]
)


class RuleOut(SQLModel):
    code: str
    title: str
    severity: str
    status: str
    legal_basis: str
    enabled: bool
    findings: int


class PlacementOut(SQLModel):
    observation_id: uuid.UUID
    url: str


class FindingBase(SQLModel):
    id: uuid.UUID
    rule_code: str
    rule_title: str | None
    severity: str | None
    legal_basis: str | None
    status: str
    quote: str
    explanation: str
    confidence: float
    created_at: datetime
    # every place the same text of the same advertiser was seen (language versions too)
    placements: list[PlacementOut]
    placements_count: int


class FindingListItem(FindingBase):
    observation_id: uuid.UUID
    text: str
    url: str
    channel: str  # Telegram channel or website host
    source_kind: str  # tg_channel | url
    ad_type: str | None
    published_at: datetime | None


class FindingsPublic(SQLModel):
    data: list[FindingListItem]
    count: int


class EvidenceOut(SQLModel):
    id: uuid.UUID
    kind: str
    storage_key: str
    sha256: str
    created_at: datetime


class ChannelOut(SQLModel):
    id: uuid.UUID
    kind: str
    target: str
    url: str
    depth: int
    status: str
    discovered_from: str | None


class ObservationDetail(SQLModel):
    id: uuid.UUID
    external_id: str
    url: str
    text: str
    published_at: datetime | None
    fetched_at: datetime
    sphere: str | None
    ad_type: str | None
    matched: list[str]
    links: list[str]
    forwarded_from: str | None


class FindingDetail(FindingBase):
    observation: ObservationDetail
    channel: ChannelOut
    evidence: list[EvidenceOut]


INLINE_KINDS = {"screenshot", "image", "video", "audio"}


def evidence_response(ev: Evidence) -> Response:
    """Stored file; screenshots and media inline with their real type, HTML as a download."""
    try:
        data = get_bytes(ev.storage_key)
    except Exception:
        raise HTTPException(status_code=502, detail="Evidence storage unavailable")
    ext = ev.storage_key.rsplit(".", 1)[-1].lower() if "." in ev.storage_key else "bin"
    inline = ev.kind in INLINE_KINDS and ext in CONTENT_TYPES and ext != "html"
    name = f"evidence-{ev.sha256[:16]}.{ext}"
    return Response(
        content=data,
        media_type=CONTENT_TYPES[ext] if inline else "application/octet-stream",
        headers={
            "Content-Disposition": f'{"inline" if inline else "attachment"}; filename="{name}"',
            "X-Content-Type-Options": "nosniff",
            "X-Evidence-SHA256": ev.sha256,
        },
    )


def _finding_fields(f: Finding) -> dict[str, Any]:
    rule = get_rule(f.rule_code)
    placements = f.placements or [{"observation_id": str(f.observation_id), "url": ""}]
    return {
        **f.model_dump(exclude={"severity", "group_key", "placements"}),
        "rule_title": rule.title if rule else None,
        "severity": f.severity or (rule.severity if rule else None),
        "legal_basis": rule.legal_basis if rule else None,
        "placements": [PlacementOut.model_validate(p) for p in placements],
        "placements_count": len(placements),
    }


def _site(f: Frontier) -> str:
    return f.target if f.kind == "tg_channel" else f.host


def _channel_url(f: Frontier) -> str:
    return f"https://t.me/{f.target}" if f.kind == "tg_channel" else f.target


@router.get("/rules", response_model=list[RuleOut])
def list_rules(session: SessionDep) -> Any:
    """All FIN rules with the number of findings for each."""
    counts = dict(
        session.exec(
            select(Finding.rule_code, func.count()).group_by(col(Finding.rule_code))
        ).all()
    )
    return [
        RuleOut(
            code=r.code,
            title=r.title,
            severity=r.severity,
            status=r.status,
            legal_basis=r.legal_basis,
            enabled=r.enabled,
            findings=counts.get(r.code, 0),
        )
        for r in get_rules()
    ]


@router.get("/", response_model=FindingsPublic)
def list_findings(
    session: SessionDep,
    status: str | None = None,
    rule_code: str | None = None,
    ad_type: str | None = None,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> Any:
    filters: list[Any] = []
    if status:
        filters.append(Finding.status == status)
    if rule_code:
        filters.append(Finding.rule_code == rule_code)
    if ad_type:
        filters.append(Observation.ad_type == ad_type)
    count = session.exec(
        select(func.count())
        .select_from(Finding)
        .join(Observation, col(Observation.id) == Finding.observation_id)
        .where(*filters)
    ).one()
    stmt = (
        select(Finding, Observation, Frontier)
        .join(Observation, col(Observation.id) == Finding.observation_id)
        .join(Frontier, col(Frontier.id) == Observation.frontier_id)
        .where(*filters)
        .order_by(
            col(Observation.published_at).desc().nulls_last(),
            col(Finding.created_at).desc(),
            col(Finding.rule_code),
        )
        .offset(offset)
        .limit(limit)
    )
    data = [
        FindingListItem(
            **_finding_fields(f),
            text=o.text,
            url=o.url,
            channel=_site(src),
            source_kind=src.kind,
            ad_type=o.ad_type,
            published_at=o.published_at,
        )
        for f, o, src in session.exec(stmt).all()
    ]
    return FindingsPublic(data=data, count=count)


@router.get("/{finding_id}", response_model=FindingDetail)
def get_finding(session: SessionDep, finding_id: uuid.UUID) -> Any:
    finding = session.get(Finding, finding_id)
    if finding is None:
        raise HTTPException(status_code=404, detail="Finding not found")
    obs = session.get(Observation, finding.observation_id)
    if obs is None:
        raise HTTPException(status_code=404, detail="Observation not found")
    parent = aliased(Frontier)
    row = session.exec(
        select(Frontier, parent.target)
        .outerjoin(parent, col(parent.id) == Frontier.discovered_from_id)
        .where(Frontier.id == obs.frontier_id)
    ).one()
    src, discovered_from = row
    evidence = session.exec(
        select(Evidence)
        .where(Evidence.observation_id == obs.id)
        .order_by(col(Evidence.created_at))
    ).all()
    return FindingDetail(
        **_finding_fields(finding),
        observation=ObservationDetail(**obs.model_dump()),
        channel=ChannelOut(
            id=src.id,
            kind=src.kind,
            target=src.target,
            url=_channel_url(src),
            depth=src.depth,
            status=src.status,
            discovered_from=discovered_from,
        ),
        evidence=[EvidenceOut(**e.model_dump()) for e in evidence],
    )


@router.get(
    "/{finding_id}/evidence/{evidence_id}",
    response_class=Response,
    responses={200: {"content": {"application/octet-stream": {}}}},
)
def download_evidence(
    session: SessionDep, finding_id: uuid.UUID, evidence_id: uuid.UUID
) -> Response:
    """Raw evidence file: HTML as a download (untrusted), media inline."""
    finding = session.get(Finding, finding_id)
    ev = session.get(Evidence, evidence_id)
    if finding is None or ev is None or ev.observation_id != finding.observation_id:
        raise HTTPException(status_code=404, detail="Evidence not found")
    return evidence_response(ev)
