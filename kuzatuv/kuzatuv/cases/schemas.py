"""DTO модуля cases (ответы API и результаты service). Поля — по контракту с фронтом; новые поля можно добавлять."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

CaseStatus = Literal["new", "in_review", "confirmed", "dismissed"]
DecisionValue = Literal["confirmed", "dismissed"]


class CaseOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    post_id: int
    signal_id: int | None = None
    cluster_id: int | None = None
    status: CaseStatus
    assignee: str | None = None
    priority: float
    score: int = 0
    signal_status: str | None = None
    post_deleted_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class DecisionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int | None = None
    case_id: int | None = None
    decision: DecisionValue
    reason: str
    rule_ids: list[int] = Field(default_factory=list)
    decided_by: str
    decided_at: datetime


class DecisionIn(BaseModel):
    decision: DecisionValue
    reason: str = Field(..., min_length=1, max_length=5000, description="Причина решения (обязательна)")
    rule_ids: list[int] | None = None

    @field_validator("reason")
    @classmethod
    def _reason(cls, v: str) -> str:
        v = (v or "").strip()
        if not v:
            raise ValueError("Причина решения обязательна")
        return v


class DecisionResult(BaseModel):
    case: CaseOut
    decision: DecisionOut
    label_id: int | None = None


class FeatureBrief(BaseModel):
    code: str
    title: str
    weight: int


class QueueItem(BaseModel):
    #: у постов без нарушений дела нет
    case_id: int | None = None
    post_id: int
    channel: str | None = None
    channel_title: str | None = None
    published_at: datetime | None = None
    text_preview: str = ""
    score: int
    signal_status: str | None = None
    case_status: CaseStatus | None = None
    priority: float = 0
    views: int | None = None
    features: list[FeatureBrief] = Field(default_factory=list)
    cluster_id: int | None = None
    thumb_sha256: str | None = None
    signal_id: int | None = None
    assignee: str | None = None
    post_deleted: bool = False
    created_at: datetime | None = None
    #: о канале сообщил сотрудник
    reported: bool = False


class CaseHeader(BaseModel):
    id: int
    status: CaseStatus
    priority: float
    created_at: datetime
    assignee: str | None = None
    post_id: int
    signal_id: int | None = None
    cluster_id: int | None = None
    score: int = 0
    signal_status: str | None = None
    post_deleted_at: datetime | None = None
    updated_at: datetime | None = None


class PostCard(BaseModel):
    id: int
    channel: str | None = None
    channel_title: str | None = None
    url: str | None = None
    published_at: datetime | None = None
    text: str | None = None
    views: int | None = None
    has_reklama_mark: bool = False
    links: list[str] = Field(default_factory=list)
    media: list[str] = Field(default_factory=list)
    message_id: int | None = None
    html_sha256: str | None = None
    deleted: bool = False


class FeatureMatchCard(BaseModel):
    fragment: str
    source: str = "text"
    bbox: list[int] | None = None
    media_sha256: str | None = None
    start: int | None = None
    end: int | None = None


class FeatureCard(BaseModel):
    code: str
    title: str
    weight: int
    rule_id: int | None = None
    fragment: str
    source: str = "text"
    bbox: list[int] | None = None
    media_sha256: str | None = None
    start: int | None = None
    end: int | None = None
    legal_text_id: int | None = None
    matches: list[FeatureMatchCard] = Field(default_factory=list)


class SignalCard(BaseModel):
    id: int
    score: int
    status: str
    rule_set_version: int
    features: list[FeatureCard] = Field(default_factory=list)
    created_at: datetime | None = None


class LegalTextCard(BaseModel):
    id: int
    law: str
    article: str
    part: str | None = None
    text: str
    url: str


class SimilarCard(BaseModel):
    post_id: int
    channel: str | None = None
    similarity: float
    kind: str
    published_at: datetime | None = None
    thumb_sha256: str | None = None
    level: str | None = None
    url: str | None = None


class ClusterMemberCard(BaseModel):
    type: str
    value: str
    role: str | None = None
    roles: list[str] = Field(default_factory=list)


class ClusterCard(BaseModel):
    id: int
    confidence: float
    roles: dict[str, Any] = Field(default_factory=dict)
    hypotheses: dict[str, float] = Field(default_factory=dict)
    members: list[ClusterMemberCard] = Field(default_factory=list)
    top_hypothesis: str | None = None
    channels: list[str] = Field(default_factory=list)


class DomainCard(BaseModel):
    domain: str
    status: str | None = None
    trackers: list[str] = Field(default_factory=list)
    redirect_chain: list[str] = Field(default_factory=list)
    screenshot_sha256: str | None = None
    mirror_of: str | None = None


class DecisionCard(BaseModel):
    decision: DecisionValue
    reason: str
    decided_by: str
    decided_at: datetime
    rule_ids: list[int] = Field(default_factory=list)


class CaseCard(BaseModel):
    case: CaseHeader
    post: PostCard | None = None
    signal: SignalCard | None = None
    legal_texts: list[LegalTextCard] = Field(default_factory=list)
    similar: list[SimilarCard] = Field(default_factory=list)
    cluster: ClusterCard | None = None
    domains: list[DomainCard] = Field(default_factory=list)
    decisions: list[DecisionCard] = Field(default_factory=list)


class EvidenceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    case_id: int
    kind: str
    sha256: str
    name: str | None = None
    captured_at: datetime


class CaseStats(BaseModel):
    total: int = 0
    by_status: dict[str, int] = Field(default_factory=dict)
    by_signal_status: dict[str, int] = Field(default_factory=dict)
    open: int = 0
    decided: int = 0
