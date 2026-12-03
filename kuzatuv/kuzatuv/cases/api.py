"""HTTP API cases: очередь инспектора, карточка дела, решение, пакет доказательств, файлы BlobStore (раздел 7.6 ТЗ).

Токен обязателен для всех путей (подключается в ``kuzatuv/api/main.py``); решение по делу — только роль inspector.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from kuzatuv.core.blob import BlobCorruptedError, BlobNotFoundError, BlobStore, get_blob_store
from kuzatuv.core.db import SessionDep
from kuzatuv.core.security import AuthDep, InspectorDep

from . import service
from .evidence import pack_evidence, sniff_ext
from .schemas import CaseCard, CaseOut, CaseStats, DecisionIn, DecisionResult, EvidenceOut, QueueItem

router = APIRouter(tags=["cases"])

BlobDep = Annotated[BlobStore, Depends(get_blob_store)]
NOT_FOUND = "Дело не найдено"


@router.get("/v1/queue", response_model=list[QueueItem])
async def queue(
    session: SessionDep,
    principal: AuthDep,
    status: str | None = Query(
        None, description="Статус дела: new | in_review | confirmed | dismissed (через запятую), open, all"
    ),
    min_score: int | None = Query(None, ge=0, le=100),
    signal_status: str | None = Query(None, pattern="^(green|yellow|red)$"),
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
) -> list[QueueItem]:
    """Очередь дел по убыванию priority = score × ln(views + 1)."""
    try:
        return await service.list_queue(
            session, status=status, min_score=min_score, limit=limit, offset=offset, signal_status=signal_status
        )
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc)) from exc


@router.get("/v1/queue/clean", response_model=list[QueueItem])
async def queue_clean(session: SessionDep, principal: AuthDep, limit: int = Query(60, ge=1, le=300)) -> list[QueueItem]:
    """Свежие посты без нарушений (зелёные)."""
    return await service.list_clean(session, limit)


@router.get("/v1/cases/stats", response_model=CaseStats)
async def case_stats(session: SessionDep, principal: AuthDep) -> CaseStats:
    return await service.stats(session)


@router.get("/v1/cases/{case_id}", response_model=CaseCard)
async def get_case(case_id: int, session: SessionDep, principal: AuthDep) -> CaseCard:
    """Карточка: пост, признаки с фрагментами, цитаты законов, похожие, кластер, домены, решения."""
    card = await service.get_case_card(session, case_id)
    if card is None:
        raise HTTPException(404, detail=NOT_FOUND)
    return card


@router.post("/v1/cases/{case_id}/take", response_model=CaseOut)
async def take_case(case_id: int, session: SessionDep, principal: InspectorDep) -> CaseOut:
    """Взять дело в работу (new → in_review, assignee = инспектор)."""
    case = await service.take_case(session, case_id, principal.user)
    if case is None:
        raise HTTPException(404, detail=NOT_FOUND)
    return case


@router.post("/v1/cases/{case_id}/decision", response_model=DecisionResult)
async def decide(case_id: int, body: DecisionIn, session: SessionDep, principal: InspectorDep) -> DecisionResult:
    """Решение инспектора: confirmed | dismissed, причина обязательна. Метка — в classificator.labels."""
    try:
        result = await service.decide(
            session, case_id, body.decision, body.reason, principal.user, rule_ids=body.rule_ids
        )
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc)) from exc
    if result is None:
        raise HTTPException(404, detail=NOT_FOUND)
    return result


@router.get("/v1/cases/{case_id}/evidence", response_model=list[EvidenceOut])
async def list_evidence(case_id: int, session: SessionDep, principal: AuthDep) -> list[EvidenceOut]:
    """Записанные файлы пакетов доказательств (kind, sha256)."""
    if await service.get_case(session, case_id) is None:
        raise HTTPException(404, detail=NOT_FOUND)
    return await service.list_evidence(session, case_id)


@router.get(
    "/v1/cases/{case_id}/evidence.zip",
    response_class=Response,
    responses={200: {"content": {"application/zip": {}}, "description": "ZIP-пакет доказательств"}},
)
async def evidence_zip(case_id: int, session: SessionDep, principal: AuthDep, store: BlobDep) -> Response:
    """ZIP: act.json, act.pdf, исходный HTML, картинки, скриншоты лендингов, SHA256SUMS.txt."""
    result = await pack_evidence(session, case_id, principal.user, store)
    if result is None:
        raise HTTPException(404, detail=NOT_FOUND)
    return Response(
        content=result.zip_bytes,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{result.filename}"',
            "X-Evidence-SHA256": result.sha256,
        },
    )


@router.get(
    "/v1/blobs/{sha256}",
    response_class=Response,
    responses={200: {"content": {"image/*": {}, "text/html": {}}, "description": "Файл из BlobStore"}},
)
async def get_blob(sha256: str, principal: AuthDep, store: BlobDep) -> Response:
    """Файл из BlobStore по SHA-256 (картинки постов, скриншоты лендингов, исходный HTML)."""
    sha = sha256.strip().lower()
    try:
        data = await store.get(sha)
    except ValueError as exc:
        raise HTTPException(422, detail="Некорректный SHA-256") from exc
    except BlobNotFoundError as exc:
        raise HTTPException(404, detail="Файл не найден") from exc
    except BlobCorruptedError as exc:
        raise HTTPException(500, detail="Файл повреждён: хеш не совпадает") from exc
    ext, content_type = sniff_ext(data)
    if ext == "bin":
        try:
            content_type = (await store.meta(sha)).content_type or content_type
        except Exception:  # noqa: BLE001
            pass
    headers = {
        "Cache-Control": "private, max-age=31536000, immutable",
        "ETag": f'"{sha}"',
        "X-Content-Type-Options": "nosniff",
    }
    if ext == "html":
        # чужой HTML: без скриптов и доступа к origin приложения
        headers["Content-Security-Policy"] = "sandbox; default-src 'none'; img-src data:; style-src 'unsafe-inline'"
    return Response(content=data, media_type=content_type, headers=headers)
