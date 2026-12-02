"""Store rule engine results as Finding rows, one per (rule, site, quote).

The same text of the same advertiser (including language versions /uz/ /ru/ /en/ and
ru./uz./en. subdomains) is one finding with a list of placements.
"""

import hashlib
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import case, text
from sqlalchemy.dialects.postgresql import insert
from sqlmodel import Session

from app.models import Finding
from app.rules.engine import evaluate, normalize

LANG_SUBDOMAIN_RE = re.compile(r"^(?:ru|uz|en|oz|uzb|rus|eng|kr|qq)\.")
_EDGE_PUNCT = " \t\n\"'«»“”„.,:;!?—–-()[]"


@dataclass(frozen=True)
class Stored:
    rule_code: str
    finding_id: uuid.UUID
    new: bool


def site_key(site: str) -> str:
    """Advertiser key: domain without www. and language subdomain, or channel name."""
    s = site.strip().lower().removeprefix("www.")
    return LANG_SUBDOMAIN_RE.sub("", s)


def normalize_quote(quote: str) -> str:
    return " ".join(normalize(quote).casefold().split()).strip(_EDGE_PUNCT)


def group_key(rule_code: str, site: str, quote: str) -> str:
    raw = f"{rule_code}|{site_key(site)}|{normalize_quote(quote)}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def create_findings(
    session: Session, observation_id: uuid.UUID, body: str, *, site: str, url: str
) -> list[Stored]:
    """Evaluate `body`; add new findings or a placement to existing ones (no commit).

    `site`: advertiser's domain (web) or channel name (Telegram).
    """
    placement = {"observation_id": str(observation_id), "url": url}
    table = Finding.__table__  # type: ignore[attr-defined]
    out: list[Stored] = []
    for result in evaluate(body, site=site):
        ins = insert(Finding).values(
            id=uuid.uuid4(),
            observation_id=observation_id,
            group_key=group_key(result["rule_code"], site, result["quote"]),
            placements=[placement],
            created_at=datetime.now(UTC),
            **result,
        )
        stmt = ins.on_conflict_do_update(
            index_elements=["group_key"],
            set_={
                "placements": case(
                    (table.c.placements.contains([placement]), table.c.placements),
                    else_=table.c.placements.op("||")(ins.excluded.placements),
                )
            },
        ).returning(table.c.id, text("(xmax = 0) AS inserted"))
        row = session.execute(stmt).one()
        out.append(Stored(result["rule_code"], row[0], bool(row[1])))
    return out
