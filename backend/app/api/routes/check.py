"""Live check of a text for the demo: detector + FIN rules, nothing is stored."""

from typing import Any

from fastapi import APIRouter, Depends
from sqlmodel import Field, SQLModel

from app.api.deps import get_current_user
from app.collectors.site_web import detect_site
from app.detect.ad_type import classify_ad_type
from app.detect.detector import detect
from app.rules.engine import evaluate, get_rule

router = APIRouter(
    prefix="/check", tags=["check"], dependencies=[Depends(get_current_user)]
)


class CheckTextIn(SQLModel):
    text: str = Field(min_length=1, max_length=50_000)
    # advertiser domain or channel: only changes FIN-07 severity (bank -> high)
    site: str | None = Field(default=None, max_length=255)
    # page URL: used for ad_type and the news filter of website pages
    url: str | None = Field(default=None, max_length=2048)


class CheckFinding(SQLModel):
    rule_code: str
    rule_title: str | None
    severity: str
    legal_basis: str | None
    status: str
    quote: str  # exact substring of `text`
    explanation: str
    confidence: float


class CheckTextOut(SQLModel):
    is_ad: bool
    sphere: str | None
    matched: list[str]
    ad_type: str | None  # promo | product_page | aggregator; None when not an ad
    findings: list[CheckFinding]


@router.post("/text", response_model=CheckTextOut)
def check_text(body: CheckTextIn) -> Any:
    """Findings are computed even when the detector says it is not an ad (`is_ad`)."""
    text = body.text
    is_ad, sphere, matched = detect_site(text) if body.url else detect(text)
    findings = []
    for f in evaluate(text, site=body.site):
        rule = get_rule(f["rule_code"])
        findings.append(
            CheckFinding(
                **f,
                rule_title=rule.title if rule else None,
                legal_basis=rule.legal_basis if rule else None,
            )
        )
    return CheckTextOut(
        is_ad=is_ad,
        sphere=sphere,
        matched=matched,
        ad_type=classify_ad_type("url", body.url or "", text) if is_ad else None,
        findings=findings,
    )
