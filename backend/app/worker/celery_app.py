# mypy: disable-error-code="untyped-decorator,no-untyped-call"
from celery import Celery
from celery.signals import worker_process_init
from kombu import Queue  # type: ignore[attr-defined]

from app.core.config import settings

celery_app = Celery(
    "adguard",
    broker=settings.REDIS_URL,
    backend=settings.REDIS_URL,
    include=["app.worker.tasks"],
)

celery_app.conf.update(
    task_queues=(
        Queue("default"),
        Queue("tg"),
        Queue("web"),
        Queue("ai"),
        Queue("browser"),
        Queue("media"),
    ),  # fmt: skip
    task_default_queue="default",
    task_routes={
        "app.worker.tasks.crawl_tg_channel": {"queue": "tg"},
        "app.worker.tasks.crawl_site_batch": {"queue": "web"},
        "app.worker.tasks.search_queries": {"queue": "web"},
        # headless Chromium: separate worker with concurrency 1 (max 2 tabs)
        "app.worker.tasks.render_js_batch": {"queue": "browser"},
        "app.worker.tasks.screenshot_batch": {"queue": "browser"},
        "app.worker.tasks.download_tg_media": {"queue": "media"},
    },
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    task_ignore_result=True,
    timezone="UTC",
    beat_schedule={
        "schedule-due": {
            "task": "app.worker.tasks.schedule_due",
            "schedule": 60.0,
        },
        "crawl-sites": {
            "task": "app.worker.tasks.crawl_site_batch",
            "schedule": 30.0,
            # a batch that waited longer than this is dropped, the next one comes soon
            "options": {"expires": 25},
        },
        "screenshots": {
            "task": "app.worker.tasks.screenshot_batch",
            "schedule": 60.0,
            "options": {"expires": 55},
        },
        "search-queries": {
            "task": "app.worker.tasks.search_queries",
            "schedule": 6 * 3600.0,
        },
    },
)


@worker_process_init.connect
def _reset_db_pool(**_: object) -> None:
    """Forked worker processes must not reuse the parent's DB connections."""
    from app.core.db import engine

    engine.dispose(close=False)
