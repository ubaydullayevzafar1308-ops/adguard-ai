"""HTTP API classificator: сигналы постов и метки инспекторов (раздел 7.4 ТЗ; токен обязателен для всех путей)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from kuzatuv.core.db import SessionDep
from kuzatuv.core.security import AdminDep, AuthDep, InspectorDep

from . import service
from .schemas import LabelIn, LabelOut, SignalOut

router = APIRouter(tags=["classificator"])


@router.get("/v1/signals", response_model=list[SignalOut])
async def list_signals(
    session: SessionDep,
    principal: AuthDep,
    status: list[str] | None = Query(None, description="green | yellow | red (можно несколько)"),
    min_score: int | None = Query(None, ge=0, le=100),
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
) -> list[SignalOut]:
    """Последние сигналы постов (по одному на пост), по убыванию балла."""
    try:
        return await service.list_signals(session, status=status, min_score=min_score, limit=limit, offset=offset)
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc)) from exc


@router.get("/v1/signals/stats")
async def signal_stats(session: SessionDep, principal: AuthDep) -> dict[str, int]:
    """Число постов по статусу последнего сигнала."""
    return await service.signal_counts(session)


@router.get("/v1/signals/by-id/{signal_id}", response_model=SignalOut)
async def get_signal(signal_id: int, session: SessionDep, principal: AuthDep) -> SignalOut:
    sig = await service.get_signal(session, signal_id)
    if sig is None:
        raise HTTPException(404, detail="Сигнал не найден")
    return sig


@router.get("/v1/signals/{post_id}", response_model=SignalOut)
async def get_latest_signal(post_id: int, session: SessionDep, principal: AuthDep) -> SignalOut:
    """Актуальный сигнал поста: балл, статус, признаки с весами и фрагментами, версия набора правил."""
    sig = await service.get_latest_signal(session, post_id)
    if sig is None:
        raise HTTPException(404, detail="Сигнал для поста не найден")
    return sig


@router.get("/v1/signals/{post_id}/history", response_model=list[SignalOut])
async def get_signal_history(post_id: int, session: SessionDep, principal: AuthDep) -> list[SignalOut]:
    """Все сигналы поста (новые первыми); у каждого своя ``rule_set_version``."""
    return await service.get_signal_history(session, post_id)


@router.post("/v1/signals/{post_id}/recompute", response_model=SignalOut)
async def recompute_signal(post_id: int, session: SessionDep, principal: AdminDep) -> SignalOut:
    """Пересчитать сигнал поста по активному набору правил (роль admin)."""
    sig = await service.recompute(session, post_id, reason="api")
    if sig is None:
        raise HTTPException(404, detail="Пост не найден или набор правил не опубликован")
    return sig


@router.get("/v1/labels", response_model=list[LabelOut])
async def list_labels(
    session: SessionDep,
    principal: AuthDep,
    post_id: int | None = Query(None, ge=1),
    limit: int = Query(500, ge=1, le=5000),
) -> list[LabelOut]:
    return await service.get_labels(session, post_id=post_id, limit=limit)


@router.post("/v1/labels", response_model=LabelOut, status_code=201)
async def add_label(body: LabelIn, session: SessionDep, principal: InspectorDep) -> LabelOut:
    """Метка инспектора по посту (обычно ставится решением по делу в cases). Роль inspector."""
    try:
        return await service.add_label(
            session, body.post_id, body.label, principal.user, case_id=body.case_id, reason=body.reason
        )
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc)) from exc
