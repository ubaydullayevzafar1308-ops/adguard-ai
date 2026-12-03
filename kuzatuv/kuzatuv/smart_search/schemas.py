"""DTO модуля smart_search (ответы API и service).

Все модели поддерживают и атрибуты, и доступ как к словарю (``item.post_id`` и ``item["post_id"]``,
``item.get("kind")``): в согласованном списке функций ``similar_posts`` описан как ``list[{post_id, similarity,
kind}]``.

Шкала ``similarity`` — проценты 0..100 (для текста — Jaccard × 100). В событии ``creative.grouped.v1``
``similarity`` — доля 0..1 (контракт CONVENTIONS §4.3).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

MatchKind = Literal["image", "text"]
MatchLevel = Literal["same", "probable"]
ImageLevel = Literal["same", "probable", "different"]


class _DictAccess(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    def __getitem__(self, key: str) -> Any:
        if key not in type(self).model_fields:
            raise KeyError(key)
        return getattr(self, key)

    def __contains__(self, key: object) -> bool:
        return isinstance(key, str) and key in type(self).model_fields

    def get(self, key: str, default: Any = None) -> Any:
        return getattr(self, key, default) if key in type(self).model_fields else default

    def keys(self) -> list[str]:
        return list(type(self).model_fields)


class SimilarPost(_DictAccess):
    """Похожий пост: лучшая пара (картинка или текст)."""

    post_id: int
    similarity: float = Field(description="0..100 %; для текста — Jaccard × 100")
    kind: MatchKind
    level: MatchLevel = Field(description="same — та же кампания (≥ 88 / Jaccard ≥ 0.8), probable — 72–88")
    level_label: str
    kinds: list[MatchKind] = Field(default_factory=list, description="все виды совпадения с этим постом")
    image_similarity: float | None = None
    text_jaccard: float | None = None
    group_id: int | None = None
    channel_id: int | None = None
    username: str | None = None
    permalink: str | None = None
    published_at: datetime | None = None


class SimilarPostsOut(_DictAccess):
    post_id: int
    group_id: int | None = None
    items: list[SimilarPost] = Field(default_factory=list)


class CreativeGroupMemberOut(_DictAccess):
    post_id: int
    similarity: float = Field(description="0..100 %: сходство с постом группы, по которому пост присоединён")
    kind: MatchKind
    matched_post_id: int | None = None
    added_at: datetime
    channel_id: int | None = None
    username: str | None = None
    permalink: str | None = None
    published_at: datetime | None = None


class CreativeGroupOut(_DictAccess):
    id: int
    created_at: datetime
    updated_at: datetime
    size: int
    channels_count: int = Field(description="в скольких каналах найдена кампания")
    channels: list[str] = Field(default_factory=list)
    members: list[CreativeGroupMemberOut] = Field(default_factory=list)


class CreativeGroupSummary(_DictAccess):
    id: int
    created_at: datetime
    updated_at: datetime
    size: int
    channels_count: int
    post_ids: list[int] = Field(default_factory=list)


class ImageSearchHit(_DictAccess):
    post_id: int
    media_sha256: str
    similarity: float = Field(description="0..100 %, формула 7.2")
    level: ImageLevel
    level_label: str
    hamming: int
    cosine: float
    group_id: int | None = None


class ImageSearchOut(_DictAccess):
    media_sha256: str
    models: dict[str, str] = Field(default_factory=dict)
    min_similarity: float
    items: list[ImageSearchHit] = Field(default_factory=list)


class TextSearchHit(_DictAccess):
    post_id: int
    jaccard: float = Field(description="Jaccard по MinHash 0..1")
    same_text: bool = Field(description="Jaccard ≥ 0.8 — та же формулировка")
    contains: bool = Field(description="нормализованный текст поста содержит нормализованный запрос")
    snippet: str = Field(description="фрагмент нормализованного текста (телефоны замаскированы)")
    group_id: int | None = None


class TextSearchOut(_DictAccess):
    query_norm: str
    items: list[TextSearchHit] = Field(default_factory=list)


class GroupedEvent(_DictAccess):
    group_id: int
    post_id: int
    similarity: float
    kind: MatchKind
    matched_post_id: int | None = None


class IndexReport(_DictAccess):
    """Итог индексации поста (обработчик ``post.captured.v1``)."""

    post_id: int
    found: bool = True
    images_total: int = 0
    images_indexed: int = 0
    images_reused: int = 0
    images_failed: int = 0
    text_indexed: bool = False
    matches: list[SimilarPost] = Field(default_factory=list)
    group_id: int | None = None
    grouped: list[GroupedEvent] = Field(default_factory=list)
    discovered: list[str] = Field(default_factory=list)
