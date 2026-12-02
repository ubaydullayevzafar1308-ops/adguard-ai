"""Screenshots and Telegram media for ads collected before they existed.

    python -m app.scripts.backfill_capture               # screenshots + media
    python -m app.scripts.backfill_capture --only shots
    python -m app.scripts.backfill_capture --only media

Screenshots use the browser lock, so the "browser" worker and this script never run
more than 2 tabs together; the script pauses between batches so the worker's tasks get
the browser too. Failed screenshots are retried after a day.
"""

import argparse
import logging
import time
from collections import Counter

from sqlmodel import Session

from app.collectors import browser
from app.core.db import engine
from app.crawl.ratelimit import RateLimited
from app.worker import capture

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger(__name__)

SHOT_BATCH = 10
YIELD_SEC = 3  # pause between batches: lets render_js_batch / screenshot_batch take the lock


def backfill_screenshots() -> Counter[str]:
    total: Counter[str] = Counter()
    while True:
        with browser.browser_lock(wait=600) as got:
            if not got:
                logger.warning("browser busy, stop")
                break
            with Session(engine) as session:
                stats = capture.take_screenshots(session, SHOT_BATCH)
        if not stats:
            break
        total.update(stats)
        logger.info("screenshots so far: %s", dict(total))
        time.sleep(YIELD_SEC)
    return total


def backfill_media() -> Counter[str]:
    total: Counter[str] = Counter()
    with Session(engine) as session:
        pending = capture.pending_media(session)
        logger.info("telegram ads without media: %d", len(pending))
        for oid, external_id in pending:
            channel, _, num = external_id.rpartition("/")
            try:
                media = capture.fetch_post_media(channel, int(num))
            except (RateLimited, ValueError) as e:
                total["error"] += 1
                logger.info("%s: %s", external_id, e)
                continue
            if media is None:
                total["no_preview"] += 1
                continue
            if not media:
                total["posts_without_media"] += 1
                continue
            stats = capture.save_media(session, oid, media)
            total.update(stats)
            total["posts_with_media"] += 1
            logger.info("%s: %s", external_id, dict(stats))
    return total


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", choices=["shots", "media"])
    args = parser.parse_args()
    if args.only in (None, "media"):
        logger.info("media: %s", dict(backfill_media()))
    if args.only in (None, "shots"):
        logger.info("screenshots: %s", dict(backfill_screenshots()))


if __name__ == "__main__":
    main()
