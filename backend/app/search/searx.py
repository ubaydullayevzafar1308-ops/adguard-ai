"""SearXNG client: queries from queries.yaml -> candidate URLs for the frontier."""

from pathlib import Path
from typing import Any, TypedDict

import httpx
import yaml

from app.collectors.site_web import filter_links
from app.core.config import settings

QUERIES_PATH = Path(__file__).with_name("queries.yaml")
TIMEOUT = 30
PAUSE_SEC = 5.0
MAX_URL = 2048


class Query(TypedDict):
    q: str
    lang: str


def load_queries(path: Path = QUERIES_PATH) -> list[Query]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    out: list[Query] = []
    for item in data["queries"]:
        q = " ".join(str(item["q"]).split())
        if q and all(q != x["q"] for x in out):
            out.append(Query(q=q, lang=str(item.get("lang") or "all")))
    return out


def parse_results(data: dict[str, Any]) -> list[str]:
    """Result URLs from a SearXNG JSON answer, filtered (no social / excluded sites)."""
    urls = [
        r["url"]
        for r in data.get("results") or []
        if isinstance(r, dict) and isinstance(r.get("url"), str)
    ]
    return [u for u in filter_links(urls) if len(u) <= MAX_URL]


def search(client: httpx.Client, query: Query) -> dict[str, Any]:
    resp = client.get(
        f"{settings.SEARXNG_URL.rstrip('/')}/search",
        params={"q": query["q"], "format": "json", "language": query["lang"]},
    )
    resp.raise_for_status()
    data: dict[str, Any] = resp.json()
    return data
