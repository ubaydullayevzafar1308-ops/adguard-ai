"""Статический сервер синтетических лендингов: ``<root>/<host>/<path>`` (генерирует data/synthetic/make_synthetic.py).

``https://go.fastprofit.example/?utm=1`` → ``<root>/go.fastprofit.example/index.html``;
``https://fastprofit.example/start`` → ``<root>/fastprofit.example/start/index.html``.
Выход за пределы каталога (``..``, симлинки наружу) запрещён.
"""

from __future__ import annotations

import mimetypes
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".htm": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".svg": "image/svg+xml",
    ".pdf": "application/pdf",
    ".txt": "text/plain; charset=utf-8",
}


@dataclass(frozen=True)
class LocalFile:
    path: Path
    content_type: str
    body: bytes
    headers: dict[str, str]


class LandingStore:
    def __init__(self, root: Path) -> None:
        self.root = Path(root).resolve()

    def hosts(self) -> list[str]:
        if not self.root.is_dir():
            return []
        return sorted(p.name for p in self.root.iterdir() if p.is_dir())

    def resolve(self, host: str, path: str) -> Path | None:
        host = host.rstrip(".").lower()
        if not host or "/" in host or "\\" in host or host in {".", ".."}:
            return None
        parts = [p for p in PurePosixPath(unquote(path or "/")).parts if p not in ("/", "")]
        if any(p in (".", "..") or "\\" in p for p in parts):
            return None
        candidate = (self.root / host).joinpath(*parts)
        try:
            resolved = candidate.resolve()
        except OSError:
            return None
        if not resolved.is_relative_to(self.root):
            return None
        if resolved.is_dir():
            resolved = resolved / "index.html"
        elif not resolved.exists() and not resolved.suffix:
            resolved = resolved / "index.html"
        if resolved.is_file() and resolved.resolve().is_relative_to(self.root):
            return resolved
        return None

    def get(self, url: str) -> LocalFile | None:
        parts = urlsplit(url)
        path = self.resolve(parts.hostname or "", parts.path)
        if path is None:
            return None
        ctype = CONTENT_TYPES.get(path.suffix.lower()) or mimetypes.guess_type(path.name)[0]
        ctype = ctype or "application/octet-stream"
        headers = {"Content-Type": ctype, "Cache-Control": "no-store", "X-Kuzatuv-Sandbox": "landing"}
        if not ctype.startswith(("text/", "image/", "application/javascript", "application/json")):
            # не-HTML документ (PDF и т.п.) — браузер воспримет как загрузку, а загрузки запрещены
            headers["Content-Disposition"] = f'attachment; filename="{path.name}"'
        return LocalFile(path=path, content_type=ctype, body=path.read_bytes(), headers=headers)
