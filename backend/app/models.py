import uuid
from datetime import UTC, datetime
from typing import Any

from pydantic import EmailStr
from sqlalchemy import JSON, Column, DateTime, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, Relationship, SQLModel


def get_datetime_utc() -> datetime:
    return datetime.now(UTC)


# Shared properties
class UserBase(SQLModel):
    email: EmailStr = Field(unique=True, index=True, max_length=255)
    is_active: bool = True
    is_superuser: bool = False
    full_name: str | None = Field(default=None, max_length=255)


# Properties to receive via API on creation
class UserCreate(UserBase):
    password: str = Field(min_length=8, max_length=128)


class UserRegister(SQLModel):
    email: EmailStr = Field(max_length=255)
    password: str = Field(min_length=8, max_length=128)
    full_name: str | None = Field(default=None, max_length=255)


# Properties to receive via API on update, all are optional
class UserUpdate(SQLModel):
    email: EmailStr | None = Field(default=None, max_length=255)
    is_active: bool | None = None
    is_superuser: bool | None = None
    full_name: str | None = Field(default=None, max_length=255)
    password: str | None = Field(default=None, min_length=8, max_length=128)


class UserUpdateMe(SQLModel):
    full_name: str | None = Field(default=None, max_length=255)
    email: EmailStr | None = Field(default=None, max_length=255)


class UpdatePassword(SQLModel):
    current_password: str = Field(min_length=8, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)


# Database model, database table inferred from class name
class User(UserBase, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    hashed_password: str
    created_at: datetime | None = Field(default_factory=get_datetime_utc)
    items: list[Item] = Relationship(back_populates="owner", cascade_delete=True)


# Properties to return via API, id is always required
class UserPublic(UserBase):
    id: uuid.UUID
    created_at: datetime | None = None


class UsersPublic(SQLModel):
    data: list[UserPublic]
    count: int


# Shared properties
class ItemBase(SQLModel):
    title: str = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=255)


# Properties to receive on item creation
class ItemCreate(ItemBase):
    pass


# Properties to receive on item update
class ItemUpdate(SQLModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=255)


# Database model, database table inferred from class name
class Item(ItemBase, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    created_at: datetime | None = Field(default_factory=get_datetime_utc)
    owner_id: uuid.UUID = Field(
        foreign_key="user.id", nullable=False, ondelete="CASCADE"
    )
    owner: User | None = Relationship(back_populates="items")


# Properties to return via API, id is always required
class ItemPublic(ItemBase):
    id: uuid.UUID
    owner_id: uuid.UUID
    created_at: datetime | None = None


class ItemsPublic(SQLModel):
    data: list[ItemPublic]
    count: int


# Generic message
class Message(SQLModel):
    message: str


# JSON payload containing access token
class Token(SQLModel):
    access_token: str
    token_type: str = "bearer"


# Contents of JWT token
class TokenPayload(SQLModel):
    sub: str | None = None


class NewPassword(SQLModel):
    token: str
    new_password: str = Field(min_length=8, max_length=128)


# ---------------------------------------------------------------------------
# AdGuard AI: crawler tables
# ---------------------------------------------------------------------------


def _tz_column(*, index: bool = False, nullable: bool = True) -> Any:
    return Column(DateTime(timezone=True), index=index, nullable=nullable)


class Frontier(SQLModel, table=True):
    """Source to crawl: Telegram channel, URL or domain."""

    __table_args__ = (
        UniqueConstraint("kind", "target", name="uq_frontier_kind_target"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    kind: str = Field(max_length=32)  # tg_channel | url | domain
    target: str = Field(max_length=2048)
    host: str = Field(max_length=255, index=True)
    priority: float = 1.0
    next_fetch_at: datetime = Field(
        default_factory=get_datetime_utc,
        sa_column=_tz_column(index=True, nullable=False),
    )
    depth: int = 0
    discovered_from_id: uuid.UUID | None = Field(
        default=None, foreign_key="frontier.id", nullable=True, ondelete="SET NULL"
    )
    last_seen_item: str | None = Field(default=None, max_length=255)
    hits: int = 0
    misses: int = 0
    errors: int = 0
    status: str = Field(default="active", max_length=32, index=True)
    # Origin: seed | telegram | site | search:<query>
    source: str | None = Field(default=None, max_length=255)
    created_at: datetime = Field(
        default_factory=get_datetime_utc, sa_column=_tz_column(nullable=False)
    )


class Observation(SQLModel, table=True):
    """One version of one post/page as seen by the crawler."""

    __table_args__ = (
        UniqueConstraint(
            "frontier_id", "external_id", "content_hash", name="uq_observation_version"
        ),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    frontier_id: uuid.UUID = Field(
        foreign_key="frontier.id", nullable=False, ondelete="CASCADE", index=True
    )
    external_id: str = Field(max_length=512)  # "channel/123"
    url: str = Field(max_length=2048)
    text: str = Field(default="", sa_column=Column(Text, nullable=False))
    published_at: datetime | None = Field(default=None, sa_column=_tz_column())
    fetched_at: datetime = Field(
        default_factory=get_datetime_utc, sa_column=_tz_column(nullable=False)
    )
    content_hash: str = Field(max_length=64, index=True)
    raw_key: str | None = Field(default=None, max_length=512)
    links: list[str] = Field(
        default_factory=list, sa_column=Column(JSON, nullable=False)
    )
    forwarded_from: str | None = Field(default=None, max_length=2048)
    is_ad: bool | None = Field(default=None, index=True)
    # promo | product_page | aggregator (only for ads)
    ad_type: str | None = Field(default=None, max_length=32, index=True)
    sphere: str | None = Field(default=None, max_length=64)
    matched: list[str] = Field(
        default_factory=list, sa_column=Column(JSON, nullable=False)
    )


class Evidence(SQLModel, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    observation_id: uuid.UUID = Field(
        foreign_key="observation.id", nullable=False, ondelete="CASCADE", index=True
    )
    kind: str = Field(max_length=32)  # html | screenshot | image | video | audio
    storage_key: str = Field(max_length=512)
    sha256: str = Field(max_length=64)
    created_at: datetime = Field(
        default_factory=get_datetime_utc, sa_column=_tz_column(nullable=False)
    )


class Finding(SQLModel, table=True):
    """AI verdict on an observation (placeholder, no logic yet)."""

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    observation_id: uuid.UUID = Field(
        foreign_key="observation.id", nullable=False, ondelete="CASCADE", index=True
    )
    rule_code: str = Field(max_length=64, index=True)
    status: str = Field(max_length=32)  # match | needs_review | insufficient_evidence
    severity: str | None = Field(default=None, max_length=16)
    quote: str = Field(default="", sa_column=Column(Text, nullable=False))
    explanation: str = Field(default="", sa_column=Column(Text, nullable=False))
    confidence: float = 0.0
    # sha1(rule_code | site | normalized quote): one finding per text per site
    group_key: str | None = Field(default=None, max_length=40, unique=True)
    # every place the same text was seen: [{"observation_id", "url"}]
    placements: list[dict[str, str]] = Field(
        default_factory=list, sa_column=Column(JSONB, nullable=False)
    )
    created_at: datetime = Field(
        default_factory=get_datetime_utc, sa_column=_tz_column(nullable=False)
    )


class Domain(SQLModel, table=True):
    domain: str = Field(primary_key=True, max_length=255)
    source: str = Field(max_length=32)  # telegram | site | ct
    first_seen_observation_id: uuid.UUID | None = Field(
        default=None, foreign_key="observation.id", nullable=True, ondelete="SET NULL"
    )
    count: int = 0
    created_at: datetime = Field(
        default_factory=get_datetime_utc, sa_column=_tz_column(nullable=False)
    )
