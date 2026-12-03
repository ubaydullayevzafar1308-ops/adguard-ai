"""DTO модуля graph (Pydantic v2): ответы API и результаты service-функций.

Телефоны: в DTO только хеш (``value`` узла ``phone_hash``) и маска (``label`` / ``phone_masks``) —
номера в открытом виде нет.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

DomainStatus = Literal["new", "mirror", "requested", "blocked", "blocked_but_active"]
Addressee = Literal["telegram", "registrar", "hosting", "payment"]
RequestStatus = Literal["draft", "sent", "answered", "cancelled"]


class PostEvidence(BaseModel):
    """Улики поста (для classificator и карточки дела)."""

    post_id: int
    channel: str | None = None
    domains: list[str] = Field(default_factory=list)
    #: конечные домены (после редиректов)
    final_domains: list[str] = Field(default_factory=list)
    bots: list[str] = Field(default_factory=list)
    promos: list[str] = Field(default_factory=list)
    #: HMAC телефонов (hash_phone)
    phone_hashes: list[str] = Field(default_factory=list)
    #: маски телефонов для экрана: ``+998 90 ***-**-12``
    phone_masks: list[str] = Field(default_factory=list)
    trackers: list[str] = Field(default_factory=list)
    #: упомянутые каналы
    mentions: list[str] = Field(default_factory=list)
    creative_groups: list[str] = Field(default_factory=list)
    text_prints: list[str] = Field(default_factory=list)


class DomainOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    domain: str
    status: DomainStatus
    trackers: list[str] = Field(default_factory=list)
    redirect_chain: list[str] = Field(default_factory=list)
    screenshot_sha256: str | None = None
    last_checked_at: datetime | None = None
    mirror_of: str | None = None
    http_status: int | None = None
    reason: str | None = None
    source: str | None = None
    blocked_at: date | None = None


class NodeOut(BaseModel):
    id: int
    type: str
    value: str
    #: подпись для экрана (для phone_hash — маска телефона)
    label: str | None = None
    roles: list[str] = Field(default_factory=list)
    pagerank: float | None = None


class EdgeOut(BaseModel):
    id: int
    src_node: int
    dst_node: int
    evidence: str
    weight: float
    post_id: int | None = None
    seen_at: datetime | None = None


class PairOut(BaseModel):
    """Пара каналов: общие улики и уверенность «один заказчик» (noisy-OR)."""

    a: str
    b: str
    confidence: float
    groups: dict[str, float]
    shared: list[str]


class RequestOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    cluster_id: int
    addressee: Addressee
    target_type: str
    target: str
    draft_text: str
    status: RequestStatus
    created_at: datetime
    updated_at: datetime
    sent_by: str | None = None
    sent_at: datetime | None = None


class ClusterSummary(BaseModel):
    id: int
    confidence: float
    algo_version: str
    updated_at: datetime
    hypotheses: dict[str, float] = Field(default_factory=dict)
    top_hypothesis: str | None = None
    channels: list[str] = Field(default_factory=list)
    destinations: list[str] = Field(default_factory=list)
    origin: str | None = None
    has_red: bool = False
    members_count: int = 0


class ClusterDetail(ClusterSummary):
    roles: dict[str, list[str]] = Field(default_factory=dict)
    origin_node: NodeOut | None = None
    nodes: list[NodeOut] = Field(default_factory=list)
    edges: list[EdgeOut] = Field(default_factory=list)
    pairs: list[PairOut] = Field(default_factory=list)
    post_ids: list[int] = Field(default_factory=list)
    domains: list[DomainOut] = Field(default_factory=list)
    requests: list[RequestOut] = Field(default_factory=list)
    features: dict[str, Any] = Field(default_factory=dict)
    #: общие улики: «metrika:96170431 — 3 канала», телефоны — маской
    shared_evidence: list[dict[str, Any]] = Field(default_factory=list)


class RejectedRow(BaseModel):
    row: int
    value: str | None = None
    reason: str


class ImportReport(BaseModel):
    """Итог импорта заблокированных доменов: сколько принято и почему отклонено."""

    total: int = 0
    accepted: int = 0
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    rejected: list[RejectedRow] = Field(default_factory=list)
    mirrors_found: list[str] = Field(default_factory=list)


class PaymentRequestIn(BaseModel):
    """Тело ``POST /v1/clusters/{id}/requests/payment``: ресурс, принимающий платежи (домен, URL или @бот)."""

    target: str = Field(min_length=3, max_length=300)


class RequestSendIn(BaseModel):
    """Тело ``POST /v1/requests/{id}/send`` (необязательно)."""

    note: str | None = Field(default=None, max_length=2000)
