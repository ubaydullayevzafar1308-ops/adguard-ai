"""HTTP API модуля graph (раздел 7.5 ТЗ).

* ``GET /v1/clusters?min_confidence=`` — сети с уверенностью ≥ порога (0..1);
* ``GET /v1/clusters/{id}`` — профиль сети: узлы, общие улики, уверенность, роли, гипотезы, домены, запросы;
* ``GET /v1/domains?status=`` — домены (``new``/``mirror``/``requested``/``blocked``/``blocked_but_active``);
* ``GET /v1/blocklist/export?format=csv|xlsx`` — выгрузка для запроса на блокировку;
* дополнительно: ``GET /v1/domains/{domain}``, ``GET /v1/requests``, ``POST /v1/requests/{id}/send`` (inspector),
  ``POST /v1/clusters/{id}/requests/payment`` (inspector, черновик запроса в платёжную систему),
  ``GET /v1/graph/posts/{post_id}/evidence``, ``POST /v1/clusters/rebuild`` (admin).

Все пути требуют токен. Телефоны в ответах — только маска (``+998 90 ***-**-12``) и HMAC-хеш.
Ссылки здесь не разрешаются и песочница не вызывается — это делает только конвейер (worker-pipeline).
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Response

from kuzatuv.core.db import SessionDep
from kuzatuv.core.security import AdminDep, AuthDep, InspectorDep

from . import service
from .schemas import (
    ClusterDetail,
    ClusterSummary,
    DomainOut,
    DomainStatus,
    PaymentRequestIn,
    PostEvidence,
    RequestOut,
    RequestSendIn,
    RequestStatus,
)

router = APIRouter(tags=["graph"])


@router.get("/v1/clusters", response_model=list[ClusterSummary])
async def list_clusters(
    session: SessionDep,
    principal: AuthDep,
    min_confidence: Annotated[float | None, Query(ge=0, le=1, description="Минимальная уверенность, 0..1")] = None,
) -> list[ClusterSummary]:
    return await service.list_clusters(session, min_confidence)


@router.post("/v1/clusters/rebuild", response_model=list[int])
async def rebuild_clusters(session: SessionDep, principal: AdminDep) -> list[int]:
    """Пересчитать все кластеры по всему графу (union-find + Louvain)."""
    return await service.rebuild_clusters(session)


@router.get("/v1/clusters/{cluster_id}", response_model=ClusterDetail)
async def get_cluster(cluster_id: int, session: SessionDep, principal: AuthDep) -> ClusterDetail:
    cluster = await service.get_cluster(session, cluster_id)
    if cluster is None:
        raise HTTPException(404, detail="Кластер не найден")
    return cluster


@router.get("/v1/domains", response_model=list[DomainOut])
async def list_domains(
    session: SessionDep,
    principal: AuthDep,
    status: Annotated[DomainStatus | None, Query(description="Статус домена")] = None,
) -> list[DomainOut]:
    return await service.list_domains(session, status)


@router.get("/v1/domains/{domain}", response_model=DomainOut)
async def get_domain(domain: str, session: SessionDep, principal: AuthDep) -> DomainOut:
    row = await service.get_domain(session, domain)
    if row is None:
        raise HTTPException(404, detail="Домен не найден")
    return row


@router.get("/v1/blocklist/export")
async def export_blocklist(
    session: SessionDep,
    principal: AuthDep,
    format: Annotated[Literal["csv", "xlsx"], Query(description="csv или xlsx")] = "csv",  # noqa: A002
    status: Annotated[list[DomainStatus] | None, Query(description="Статусы (по умолчанию — для блокировки)")] = None,
) -> Response:
    data, content_type, filename = await service.export_blocklist(session, format, status)
    return Response(
        content=data,
        media_type=content_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/v1/requests", response_model=list[RequestOut])
async def list_requests(
    session: SessionDep,
    principal: AuthDep,
    cluster_id: int | None = None,
    status: RequestStatus | None = None,
) -> list[RequestOut]:
    return await service.list_requests(session, cluster_id=cluster_id, status=status)


@router.post("/v1/requests/{request_id}/send", response_model=RequestOut)
async def send_request(
    request_id: int, session: SessionDep, principal: InspectorDep, body: RequestSendIn | None = None
) -> RequestOut:
    """Инспектор отправил официальный запрос: черновик → ``sent``, домен-цель → ``requested``."""
    try:
        row = await service.send_request(session, request_id, principal.user)
    except ValueError as exc:
        raise HTTPException(409, detail=str(exc)) from exc
    if row is None:
        raise HTTPException(404, detail="Запрос не найден")
    return row


@router.post("/v1/clusters/{cluster_id}/requests/payment", response_model=RequestOut)
async def draft_payment_request(
    cluster_id: int, body: PaymentRequestIn, session: SessionDep, principal: InspectorDep
) -> RequestOut:
    """Черновик запроса в платёжную систему по ресурсу, который указал инспектор (реквизиты не собираются)."""
    try:
        row = await service.draft_payment_request(session, cluster_id, body.target)
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc)) from exc
    if row is None:
        raise HTTPException(404, detail="Сеть не найдена")
    return row


@router.get("/v1/graph/posts/{post_id}/evidence", response_model=PostEvidence)
async def post_evidence(post_id: int, session: SessionDep, principal: AuthDep) -> PostEvidence:
    return await service.get_post_evidence(session, post_id)
