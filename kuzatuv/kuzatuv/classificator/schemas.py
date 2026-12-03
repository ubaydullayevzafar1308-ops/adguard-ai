"""DTO модуля classificator (CONVENTIONS §3.1: service возвращает Pydantic-модели, не ORM)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

SignalStatus = Literal["green", "yellow", "red"]
LabelValue = Literal["violation", "ok"]
FeatureSource = Literal["text", "ocr"]


class FeatureMatch(BaseModel):
    """Одно найденное вхождение (термин, ссылка, цена …) — для подсветки в карточке."""

    model_config = ConfigDict(extra="allow")

    fragment: str
    source: FeatureSource = "text"
    #: рамка (x0, y0, x1, y1) в пикселях картинки — для source="ocr"
    bbox: list[int] | None = None
    media_sha256: str | None = None
    #: диапазон фрагмента в исходном тексте поста (для source="text")
    start: int | None = None
    end: int | None = None
    term: str | None = None
    kind: str | None = None


class FeatureOut(BaseModel):
    """Сработавший признак: ``{code, weight, rule_id, fragment, source: "text"|"ocr", bbox?}`` (+ детали)."""

    model_config = ConfigDict(extra="allow")

    code: str
    weight: int
    rule_id: int | None = None
    rule_code: str | None = None
    fragment: str
    source: FeatureSource = "text"
    bbox: list[int] | None = None
    media_sha256: str | None = None
    matches: list[FeatureMatch] = Field(default_factory=list)
    details: dict[str, Any] = Field(default_factory=dict)


class SignalOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    post_id: int
    score: int
    status: SignalStatus
    rule_set_version: int
    features: list[FeatureOut]
    context: dict[str, Any] = Field(default_factory=dict)
    reason: str | None = None
    created_at: datetime
    recomputed_from: int | None = None

    def feature(self, code: str) -> FeatureOut | None:
        return next((f for f in self.features if f.code == code), None)

    @property
    def feature_codes(self) -> list[str]:
        return [f.code for f in self.features]


class LabelOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    post_id: int
    label: LabelValue
    by_user: str
    at: datetime
    case_id: int | None = None
    reason: str | None = None


class LabelIn(BaseModel):
    post_id: int = Field(..., ge=1)
    label: str = Field(..., description="violation | ok (синонимы: confirmed, dismissed)")
    reason: str | None = None
    case_id: int | None = None


class RecalibratedWeight(BaseModel):
    feature: str
    rule_id: int | None = None
    rule_code: str | None = None
    current_weight: int | None = None
    coefficient: float | None = None
    new_weight: int | None = None
    #: сколько размеченных постов с этим признаком: всего / violation
    support: int = 0
    support_violation: int = 0
    draft_rule_id: int | None = None
    note: str | None = None


class RecalibrationReport(BaseModel):
    ok: bool
    message: str
    rule_set_version: int | None = None
    samples: int = 0
    violations: int = 0
    oks: int = 0
    train_accuracy: float | None = None
    intercept: float | None = None
    dry_run: bool = False
    weights: list[RecalibratedWeight] = Field(default_factory=list)
    drafts_created: int = 0
