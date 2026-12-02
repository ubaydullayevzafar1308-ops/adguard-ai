"""Apply the geo filter to already collected web pages.

    python -m app.scripts.cleanup_geo [--dry-run]

A domain outside .uz is kept as a whole if at least one of its pages has 2+ Uzbek
signs (sum with a number, +998, Tashkent, Uzbek text); pages of such domains that
were skipped by the old per-page filter go back to the queue (they are downloaded
again: their rows were deleted). Pages of other domains are deleted with their
evidence rows and findings, their URLs become status=skipped; .ru/.by/.kz hosts
without such pages are skipped as a whole and their Domain rows removed.
Pages of excluded platforms (yandex, social networks) are removed too.
Signs are counted on the stored raw HTML.
"""

import argparse
import logging
from collections import Counter

from sqlmodel import Session, col, delete, select

from app.collectors import site_web
from app.core.db import engine
from app.crawl import frontier
from app.models import Domain, Frontier, Observation
from app.storage.evidence import get_bytes

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger(__name__)


def _signals(obs: Observation) -> list[str]:
    text = obs.text
    if obs.raw_key:
        try:
            html = get_bytes(obs.raw_key).decode("utf-8", errors="replace")
            text = f"{text} {site_web.visible_text(html)}"
        except Exception as e:
            logger.warning("%s: raw html unavailable (%s), using main text", obs.url, e)
    return site_web.uz_signals(text)


def cleanup(session: Session, *, dry_run: bool = False) -> Counter[str]:
    stats: Counter[str] = Counter()
    rows = session.exec(
        select(Observation, Frontier)
        .join(Frontier, col(Frontier.id) == Observation.frontier_id)
        .where(Frontier.kind == "url")
        .where(col(Frontier.host).not_like("%.uz"))
    ).all()
    # Excluded platforms (social networks, search engines, ...) are never kept.
    excluded_hosts = {f.host for _, f in rows if site_web.is_excluded(f.host)}
    rows = [(o, f) for o, f in rows if f.host not in excluded_hosts]
    # A domain is approved as a whole once one of its pages has 2+ Uzbek signs.
    approved: set[str] = set()
    for obs, f in rows:
        stats["checked"] += 1
        if site_web.is_geo_relevant(f.host, _signals(obs)):
            approved.add(f.host)
    foreign_hosts: set[str] = set()
    for obs, f in rows:
        if f.host in approved:
            stats["kept"] += 1
            continue
        stats["deleted_pages"] += 1
        stats["deleted_ads"] += bool(obs.is_ad)
        if f.host.endswith(site_web.FOREIGN_TLDS):
            foreign_hosts.add(f.host)
        if not dry_run:
            session.delete(obs)  # evidence and findings go by ON DELETE CASCADE
            frontier.record_url_result(session, f.id, "geo")
    # .ru/.by/.kz hosts that were never fetched have no Uzbek signs either.
    for host in session.exec(
        select(Frontier.host).where(Frontier.kind == "url").distinct()
    ).all():
        if host.endswith(site_web.FOREIGN_TLDS):
            foreign_hosts.add(host)
    for host in foreign_hosts - approved:
        stats["skipped_hosts"] += 1
        if not dry_run:
            stats["skipped_urls"] += frontier.skip_host(session, host, "geo")
            session.exec(delete(Domain).where(col(Domain.domain) == host))
    # Approved domains: pages skipped by the per-page filter go back to the queue.
    for host in approved:
        stats["approved_hosts"] += 1
        if not dry_run:
            stats["restored_urls"] += frontier.restore_geo_host(session, host)
    for obs in session.exec(
        select(Observation)
        .join(Frontier, col(Frontier.id) == Observation.frontier_id)
        .where(col(Frontier.host).in_(excluded_hosts or {""}))
    ).all():
        stats["excluded_pages"] += 1
        if not dry_run:
            session.delete(obs)
    for host in excluded_hosts:
        stats["excluded_hosts"] += 1
        if not dry_run:
            frontier.skip_host(session, host, "excluded")
    if dry_run:
        session.rollback()
    else:
        session.commit()
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    with Session(engine) as session:
        stats = cleanup(session, dry_run=args.dry_run)
    logger.info("geo cleanup%s: %s", " (dry run)" if args.dry_run else "", dict(stats))


if __name__ == "__main__":
    main()
