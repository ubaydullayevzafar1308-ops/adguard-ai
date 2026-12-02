"""Load seed channels into the frontier.

    python -m app.scripts.load_seeds [path/to/seeds.txt]

Default path: <repo>/crawler/seeds.txt (read only).
"""

import logging
import sys
from pathlib import Path

from sqlmodel import Session

from app.core.db import engine
from app.crawl.frontier import add_seed

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

DEFAULT = Path(__file__).resolve().parents[3] / "crawler" / "seeds.txt"


def main() -> None:
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT
    added = 0
    with Session(engine) as session:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if add_seed(session, "tg_channel", line):
                added += 1
            else:
                logger.warning("seed skipped: %r", line)
        session.commit()
    logger.info("seeds loaded: %d from %s", added, path)


if __name__ == "__main__":
    main()
