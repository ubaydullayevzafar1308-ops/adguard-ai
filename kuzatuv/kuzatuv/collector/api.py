"""HTTP API модуля collector: ``GET/POST/PATCH /v1/channels``, ``GET /v1/posts?channel=&since=`` (раздел 7.1 ТЗ).

Все пути требуют токен (подключается с ``Depends(require_auth)`` в ``kuzatuv/api/main.py``).
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response, status

from kuzatuv.core.db import SessionDep
from kuzatuv.core.security import AuthDep, InspectorDep, mask_phones_for_display

from . import service, sources
from .schemas import (
    ChannelIn,
    ChannelOut,
    ChannelPatch,
    ChannelPatchByKey,
    PostCheckOut,
    PostOut,
    Priority,
    Source,
    SourceOut,
    SourcePatch,
)

router = APIRouter(tags=["collector"])


def _bad_request(exc: ValueError) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc))


@router.get("/v1/sources", response_model=list[SourceOut], summary="Потоки: источники данных и их выключатели")
async def list_sources(session: SessionDep, principal: AuthDep) -> list[SourceOut]:
    return await sources.list_sources(session)


@router.patch("/v1/sources/{code}", response_model=SourceOut, summary="Включить или выключить поток")
async def set_source(code: str, body: SourcePatch, session: SessionDep, principal: InspectorDep) -> SourceOut:
    try:
        row = await sources.set_source(session, code, body.enabled, principal.user)
    except ValueError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Поток не найден")
    return row


@router.get("/v1/channels", response_model=list[ChannelOut], summary="Список каналов")
async def list_channels(
    session: SessionDep,
    principal: AuthDep,
    enabled: bool | None = None,
    priority: Priority | None = None,
    source: Source | None = None,
    q: Annotated[str | None, Query(max_length=100, description="Поиск по username/названию")] = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 500,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[ChannelOut]:
    return await service.list_channels(
        session, enabled=enabled, priority=priority, source=source, q=q, limit=limit, offset=offset
    )


@router.get("/v1/channels/{channel_id}", response_model=ChannelOut, summary="Канал по id")
async def get_channel(channel_id: int, session: SessionDep, principal: AuthDep) -> ChannelOut:
    channel = await service.get_channel(session, channel_id)
    if channel is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Канал не найден")
    return channel


@router.post(
    "/v1/channels",
    response_model=ChannelOut,
    status_code=status.HTTP_201_CREATED,
    summary="Добавить канал (идемпотентно: существующий возвращается с кодом 200)",
)
async def create_channel(body: ChannelIn, response: Response, session: SessionDep, principal: AuthDep) -> ChannelOut:
    try:
        channel, created = await service.add_channel(
            session,
            body.username,
            source=body.source,
            priority=body.priority,
            title=body.title,
            subscribers=body.subscribers,
            enabled=body.enabled,
        )
    except ValueError as exc:
        raise _bad_request(exc) from exc
    if not created:
        response.status_code = status.HTTP_200_OK
    return channel


async def _patch(session: SessionDep, channel_id: int, body: ChannelPatch) -> ChannelOut:
    changes = body.model_dump(exclude_unset=True, exclude={"id", "username"})
    try:
        channel = await service.update_channel(session, channel_id, changes)
    except ValueError as exc:
        raise _bad_request(exc) from exc
    if channel is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Канал не найден")
    return channel


@router.patch("/v1/channels/{channel_id}", response_model=ChannelOut, summary="Изменить канал (priority, enabled…)")
async def patch_channel(channel_id: int, body: ChannelPatch, session: SessionDep, principal: AuthDep) -> ChannelOut:
    return await _patch(session, channel_id, body)


@router.patch("/v1/channels", response_model=ChannelOut, summary="Изменить канал по id или username в теле")
async def patch_channel_by_key(body: ChannelPatchByKey, session: SessionDep, principal: AuthDep) -> ChannelOut:
    if body.id is not None:
        return await _patch(session, body.id, body)
    if body.username:
        channel = await service.get_channel_by_username(session, body.username)
        if channel is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Канал не найден")
        return await _patch(session, channel.id, body)
    raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Укажите id или username канала")


def _for_display(post: PostOut) -> PostOut:
    """Телефоны людей в ответах API — маской (раздел 2 ТЗ); соседние модули берут сырой текст через service."""
    return post.model_copy(update={"text_raw": mask_phones_for_display(post.text_raw)}) if post.text_raw else post


@router.get("/v1/posts", response_model=list[PostOut], summary="Посты канала с момента since")
async def list_posts(
    session: SessionDep,
    principal: AuthDep,
    channel: Annotated[str | None, Query(max_length=200, description="username, @username, ссылка или id")] = None,
    since: Annotated[datetime | None, Query(description="ISO 8601; посты, опубликованные с этого момента")] = None,
    include_stubs: bool = True,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[PostOut]:
    posts = await service.list_posts(
        session, channel=channel, since=since, include_stubs=include_stubs, limit=limit, offset=offset
    )
    return [_for_display(p) for p in posts]


@router.get("/v1/posts/{post_id}", response_model=PostOut, summary="Пост по id")
async def get_post(post_id: int, session: SessionDep, principal: AuthDep) -> PostOut:
    post = await service.get_post(session, post_id)
    if post is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Пост не найден")
    return _for_display(post)


@router.get("/v1/posts/{post_id}/checks", response_model=list[PostCheckOut], summary="Перепроверки поста")
async def get_post_checks(post_id: int, session: SessionDep, principal: AuthDep) -> list[PostCheckOut]:
    if await service.get_post(session, post_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Пост не найден")
    return await service.get_post_checks(session, post_id)
