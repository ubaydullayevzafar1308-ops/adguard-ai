"""DTO модуля collector (Pydantic v2): ответы API и результаты service-функций."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Priority = Literal["hot", "cold"]
Source = Literal["seed", "olx", "discovered", "committee"]
CheckResult = Literal["ok", "edited", "deleted", "album"]


class ChannelOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    title: str | None = None
    subscribers: int | None = None
    priority: Priority
    enabled: bool
    source: Source
    last_polled_at: datetime | None = None
    created_at: datetime

    @property
    def url(self) -> str:
        return f"https://t.me/s/{self.username}"


class ChannelIn(BaseModel):
    """Тело ``POST /v1/channels``: username, ``@username`` или ссылка ``t.me/...``."""

    username: str = Field(min_length=1, max_length=200)
    title: str | None = Field(default=None, max_length=500)
    subscribers: int | None = Field(default=None, ge=0)
    priority: Priority = "hot"
    source: Source = "committee"
    enabled: bool = True


class ChannelPatch(BaseModel):
    """Тело ``PATCH /v1/channels/{id}`` (все поля необязательны)."""

    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, max_length=500)
    subscribers: int | None = Field(default=None, ge=0)
    priority: Priority | None = None
    enabled: bool | None = None
    source: Source | None = None


class ChannelPatchByKey(ChannelPatch):
    """Тело ``PATCH /v1/channels``: канал указывается в теле — ``id`` или ``username``."""

    id: int | None = None
    username: str | None = None


class PostOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    channel_id: int
    username: str
    message_id: int
    permalink: str
    published_at: datetime | None = None
    edited_at: datetime | None = None
    text_raw: str | None = None
    text_html_sha256: str | None = None
    text_sha256: str | None = None
    views: int | None = None
    has_reklama_mark: bool = False
    links: list[str] = Field(default_factory=list)
    mentions: list[str] = Field(default_factory=list)
    #: sha256 картинок в BlobStore
    media: list[str] = Field(default_factory=list)
    media_group_ids: list[int] = Field(default_factory=list)
    first_seen_at: datetime
    last_seen_at: datetime
    deleted_from: datetime | None = None
    deleted_to: datetime | None = None
    gap_after_min: int | None = None
    is_stub: bool = False

    @property
    def is_deleted(self) -> bool:
        return self.deleted_to is not None


class PostCheckOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    post_id: int
    checked_at: datetime
    result: CheckResult


class IngestReport(BaseModel):
    """Итог сохранения одной страницы канала."""

    channel_id: int
    username: str
    parsed: int = 0
    created: int = 0
    edited: int = 0
    unchanged: int = 0
    post_ids: list[int] = Field(default_factory=list)
    created_ids: list[int] = Field(default_factory=list)
    min_message_id: int | None = None
    max_message_id: int | None = None
    images_saved: int = 0
    images_failed: int = 0


class GapCandidate(BaseModel):
    """Пропуск в номерах: соседние посты ``a < k < b`` канала без поста ``k``."""

    channel_id: int
    username: str
    message_id: int
    prev_message_id: int
    next_message_id: int
    prev_published_at: datetime | None = None
    next_published_at: datetime | None = None


class RecheckTarget(BaseModel):
    post_id: int
    channel_id: int
    username: str
    message_id: int


class SeedReport(BaseModel):
    total: int
    created: int
    skipped: int
    rejected: list[str] = Field(default_factory=list)


class SourceOut(BaseModel):
    code: str
    title: str
    description: str
    available: bool
    enabled: bool
    updated_at: datetime | None = None
    updated_by: str | None = None
    channels: int | None = None
    channels_enabled: int | None = None
    posts_last_day: int | None = None
    last_checked_at: datetime | None = None


class SourcePatch(BaseModel):
    enabled: bool
