"""Classify collected ads (ad_type) and run the FIN rule engine over them.

    python -m app.scripts.backfill_findings            # only ads without findings / ad_type
    python -m app.scripts.backfill_findings --rebuild  # drop all findings, recompute everything

Prints how many findings each rule produced.
"""

import argparse
import logging
from collections import Counter

from sqlmodel import Session, col, delete, select

from app.core.db import engine
from app.detect.ad_type import classify_ad_type
from app.models import Finding, Frontier, Observation
from app.rules.findings import create_findings

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger(__name__)

BATCH = 500


def _placed_observations(session: Session) -> set[str]:
    out: set[str] = set()
    for placements in session.exec(select(Finding.placements)).all():
        out.update(p["observation_id"] for p in placements)
    return out


def backfill(
    session: Session, *, rebuild: bool = False
) -> tuple[Counter[str], Counter[str]]:
    """(new findings by rule, ads by type)."""
    if rebuild:
        session.exec(delete(Finding))
        session.commit()
    done = set() if rebuild else _placed_observations(session)
    stmt = (
        select(Observation, Frontier.kind, Frontier.target, Frontier.host)
        .join(Frontier, col(Frontier.id) == Observation.frontier_id)
        .where(col(Observation.is_ad).is_(True))
        .order_by(col(Observation.fetched_at), col(Observation.id))
    )
    by_rule: Counter[str] = Counter()
    by_type: Counter[str] = Counter()
    scanned = 0
    for obs, kind, target, host in session.exec(stmt).all():
        if rebuild or obs.ad_type is None:
            obs.ad_type = classify_ad_type(kind, obs.url, obs.text)
            session.add(obs)
        by_type[obs.ad_type or "?"] += 1
        if str(obs.id) not in done:
            site = target if kind == "tg_channel" else host
            for stored in create_findings(
                session, obs.id, obs.text, site=site, url=obs.url
            ):
                by_rule[stored.rule_code] += stored.new
        scanned += 1
        if scanned % BATCH == 0:
            session.commit()
    session.commit()
    logger.info("ads scanned: %d", scanned)
    return by_rule, by_type


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--rebuild", action="store_true", help="delete and recreate all findings"
    )
    args = parser.parse_args()
    with Session(engine) as session:
        by_rule, by_type = backfill(session, rebuild=args.rebuild)
        total = session.exec(select(Finding)).all()
    logger.info("ads by type: %s", dict(sorted(by_type.items())))
    logger.info("new findings: %d", sum(by_rule.values()))
    for code, n in sorted(by_rule.items()):
        logger.info("  %s: %d", code, n)
    placements = sum(len(f.placements) for f in total)
    logger.info("findings in db: %d, placements: %d", len(total), placements)


if __name__ == "__main__":
    main()
