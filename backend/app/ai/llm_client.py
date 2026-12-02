"""Client for a local LLM served by Ollama. Not wired into the pipeline yet."""

import json
import logging
from typing import Any

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)

TIMEOUT = 120.0
RETRIES = 2


class LLMClient:
    def __init__(self, url: str | None = None, model: str | None = None) -> None:
        self.url = (url or settings.OLLAMA_URL).rstrip("/")
        self.model = model or settings.OLLAMA_MODEL

    def chat_json(self, system: str, user: str) -> dict[str, Any]:
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "format": "json",
            "stream": False,
        }
        last: Exception | None = None
        for attempt in range(1 + RETRIES):
            try:
                r = httpx.post(f"{self.url}/api/chat", json=payload, timeout=TIMEOUT)
                r.raise_for_status()
                content = r.json()["message"]["content"]
                result: dict[str, Any] = json.loads(content)
                return result
            except (httpx.HTTPError, KeyError, json.JSONDecodeError) as e:
                last = e
                logger.warning("LLM call failed (attempt %d): %s", attempt + 1, e)
        raise RuntimeError(f"LLM call failed after {1 + RETRIES} attempts") from last
