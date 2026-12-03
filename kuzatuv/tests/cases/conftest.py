"""Фикстуры тестов cases.

Пост (collector) и сигнал (classificator.get_signal / get_latest_signal) подменяются словарями, остальные соседи —
настоящие (пустые таблицы graph/smart_search, сиды knowledge — где нужны цитаты). Метка решения пишется настоящим
``classificator.service.add_label``.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import pytest

TEXT = "Kazino bonus 200%! Promokod WIN777, pishi @lucky_win_bot. Тел +998 90 123-45-67"


class Fakes:
    def __init__(self) -> None:
        self.posts: dict[int, Any] = {}
        self.signals: dict[int, Any] = {}


@pytest.fixture
def fakes(monkeypatch: pytest.MonkeyPatch) -> Fakes:
    from kuzatuv.classificator import service as cls_service
    from kuzatuv.collector import service as col_service

    f = Fakes()

    async def get_post(session: Any, post_id: int) -> Any:
        return f.posts.get(int(post_id))

    async def get_posts(session: Any, ids: Any) -> list[Any]:
        return [f.posts[int(i)] for i in ids if int(i) in f.posts]

    async def get_channel(session: Any, channel_id: int) -> Any:
        return {"id": channel_id, "username": "syn_casino", "title": "Казино Канал"}

    async def get_signal(session: Any, signal_id: int) -> Any:
        return f.signals.get(int(signal_id))

    async def get_latest_signal(session: Any, post_id: int) -> Any:
        sigs = [s for s in f.signals.values() if s.post_id == post_id]
        return max(sigs, key=lambda s: s.id) if sigs else None

    monkeypatch.setattr(col_service, "get_post", get_post)
    monkeypatch.setattr(col_service, "get_posts", get_posts)
    monkeypatch.setattr(col_service, "get_channel", get_channel)
    monkeypatch.setattr(cls_service, "get_signal", get_signal)
    monkeypatch.setattr(cls_service, "get_latest_signal", get_latest_signal)
    return f


@pytest.fixture
def make_post(fakes: Fakes) -> Callable[..., Any]:
    from kuzatuv.collector.service import PostOut

    def _make(post_id: int, text: str = TEXT, **kw: Any) -> Any:
        now = datetime(2026, 12, 3, 5, 0, tzinfo=UTC)
        message_id = kw.pop("message_id", 1000 + post_id)
        post = PostOut(
            id=post_id,
            channel_id=kw.pop("channel_id", 1),
            username="syn_casino",
            message_id=message_id,
            permalink=f"https://t.me/syn_casino/{message_id}",
            published_at=now,
            text_raw=text,
            views=kw.pop("views", 1000),
            first_seen_at=now,
            last_seen_at=now,
            **kw,
        )
        fakes.posts[post_id] = post
        return post

    return _make


@pytest.fixture
def make_signal(fakes: Fakes) -> Callable[..., Any]:
    from kuzatuv.classificator.service import SignalOut

    def _make(signal_id: int, post_id: int, score: int = 95, status: str = "red", features: Any = None) -> Any:
        sig = SignalOut(
            id=signal_id,
            post_id=post_id,
            score=score,
            status=status,
            rule_set_version=1,
            features=features
            if features is not None
            else [
                {"code": "forbidden_topic", "weight": 40, "rule_id": None, "fragment": "kazino", "source": "text"},
                {
                    "code": "no_reklama_mark",
                    "weight": 15,
                    "rule_id": None,
                    "fragment": "WIN777",
                    "source": "ocr",
                    "bbox": [10, 20, 110, 60],
                    "media_sha256": "a" * 64,
                },
            ],
            created_at=datetime(2026, 12, 3, 5, 1, tzinfo=UTC),
        )
        fakes.signals[signal_id] = sig
        return sig

    return _make


@pytest.fixture
def cases_registry():  # type: ignore[no-untyped-def]
    from kuzatuv.cases.handlers import register
    from kuzatuv.core.events import HandlerRegistry

    reg = HandlerRegistry()
    register(reg)
    return reg
