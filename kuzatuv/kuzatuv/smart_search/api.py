"""HTTP API smart_search (раздел 7.2 ТЗ). Все пути требуют токен (любая роль).

* ``POST /v1/search/image`` (multipart, поле ``file``) — посты с похожей картинкой (формула 7.2, уровни);
* ``GET /v1/search/text?q=`` — посты с той же формулировкой (MinHash) или содержащие запрос;
* ``GET /v1/search/similar/{post_id}`` — похожие на пост (для вкладки «Похожие» и карточки дела);
* ``GET /v1/creative-groups`` — группы креативов (кампании); ``GET /v1/creative-groups/{id}`` — группа.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, File, HTTPException, Query, UploadFile, status

from kuzatuv.core.db import SessionDep
from kuzatuv.core.security import AuthDep

from . import service
from .schemas import CreativeGroupOut, CreativeGroupSummary, ImageSearchOut, SimilarPostsOut, TextSearchOut

router = APIRouter(tags=["smart_search"])

_IMAGE_TYPES = ("image/jpeg", "image/png", "image/webp", "image/gif", "image/bmp", "image/tiff")


@router.post("/v1/search/image", response_model=ImageSearchOut, summary="Поиск постов по картинке")
async def search_image(
    session: SessionDep,
    principal: AuthDep,
    file: Annotated[UploadFile, File(description="картинка (JPEG/PNG/WebP), до 10 МБ")],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    min_similarity: Annotated[float, Query(ge=0, le=100, description="порог сходства, %")] = (
        service.IMAGE_PROBABLE_THRESHOLD
    ),
) -> ImageSearchOut:
    content_type = (file.content_type or "").split(";")[0].strip().lower()
    if content_type and content_type not in _IMAGE_TYPES and content_type != "application/octet-stream":
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail="Нужен файл изображения (JPEG, PNG, WebP)")
    data = await file.read(service.MAX_IMAGE_BYTES + 1)
    if len(data) > service.MAX_IMAGE_BYTES:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, detail="Файл больше 10 МБ")
    try:
        return await service.search_image(session, data, limit=limit, min_similarity=min_similarity)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc


@router.get("/v1/search/text", response_model=TextSearchOut, summary="Поиск постов по тексту")
async def search_text(
    session: SessionDep,
    principal: AuthDep,
    q: Annotated[str, Query(min_length=1, max_length=service.MAX_QUERY_CHARS, description="текст")],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> TextSearchOut:
    try:
        return await service.search_text(session, q, limit=limit)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc


@router.get("/v1/search/similar/{post_id}", response_model=SimilarPostsOut, summary="Похожие на пост")
async def similar(
    post_id: int,
    session: SessionDep,
    principal: AuthDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> SimilarPostsOut:
    return await service.similar_posts_out(session, post_id, limit)


@router.get("/v1/creative-groups", response_model=list[CreativeGroupSummary], summary="Группы креативов")
async def list_groups(
    session: SessionDep,
    principal: AuthDep,
    min_size: Annotated[int, Query(ge=1, le=1000)] = 2,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[CreativeGroupSummary]:
    return await service.list_creative_groups(session, min_size=min_size, limit=limit, offset=offset)


@router.get("/v1/creative-groups/{group_id}", response_model=CreativeGroupOut, summary="Группа креативов")
async def get_group(group_id: int, session: SessionDep, principal: AuthDep) -> CreativeGroupOut:
    group = await service.get_creative_group(session, group_id)
    if group is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Группа креативов не найдена")
    return group
