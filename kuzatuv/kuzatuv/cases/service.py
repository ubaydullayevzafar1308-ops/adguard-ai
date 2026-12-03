"""Публичные функции модуля cases — единственный вход для соседей (раздел 7.6 ТЗ, CONVENTIONS §3).

Транзакцией владеет вызывающий: функции делают максимум ``flush()``.

* Дело — одно на пост (``cases.post_id`` уникален). Создаётся/обновляется идемпотентно:
  :func:`upsert_from_signal` (жёлтые сигналы — его вызывает classificator; красные — обработчик ``ad.flagged.v1``).
  ``priority = score × ln(views + 1)``; более старый сигнал не перетирает более новый.
* Данные соседей — только через их ``service`` (collector, classificator, knowledge, smart_search, graph);
  отсутствующий модуль/функция соседа = нет данных для соответствующего блока карточки.
"""

from __future__ import annotations

import importlib
import inspect
import logging
import math
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from kuzatuv.core.db import utcnow
from kuzatuv.core.events import CASE_CONFIRMED, CASE_DISMISSED, publish
from kuzatuv.core.security import mask_phones_for_display

from .models import CASE_STATUSES, Case, Decision, Evidence
from .schemas import CaseCard as CaseCard
from .schemas import (
    CaseHeader,
    ClusterCard,
    ClusterMemberCard,
    DecisionCard,
    DomainCard,
    FeatureBrief,
    FeatureCard,
    FeatureMatchCard,
    LegalTextCard,
    PostCard,
    SignalCard,
    SimilarCard,
)
from .schemas import CaseOut as CaseOut
from .schemas import CaseStats as CaseStats
from .schemas import DecisionOut as DecisionOut
from .schemas import DecisionResult as DecisionResult
from .schemas import EvidenceOut as EvidenceOut
from .schemas import QueueItem as QueueItem

log = logging.getLogger(__name__)

QUEUE_SIGNAL_STATUSES = ("yellow", "red")
OPEN_STATUSES = ("new", "in_review")
PREVIEW_LEN = 280
SIMILAR_LIMIT = 10

#: подписи признаков 7.4 (если у правила knowledge нет title)
FEATURE_TITLES: dict[str, str] = {
    "forbidden_topic": "Запрещённая тема",
    "blocked_domain": "Ссылка на заблокированный домен или зеркало",
    "similar_to_confirmed": "Похоже на подтверждённый креатив",
    "no_reklama_mark": "Нет пометки «реклама»",
    "promise": "Гарантия дохода / результата",
    "shared_promo_or_bot": "Промокод или бот в 3+ каналах",
    "obfuscation": "Маскировка текста",
    "credit_no_warning": "Кредит без предупреждения о рисках",
    "supplement_discount": "БАД со скидкой",
}

# =========================================================================== соседи


def neighbor(module: str, func_name: str) -> Callable[..., Any] | None:
    """``kuzatuv.<module>.service.<func_name>`` или None, если модуля/функции нет."""
    try:
        mod = importlib.import_module(f"kuzatuv.{module}.service")
    except ImportError as exc:
        log.debug("Модуль %s недоступен: %s", module, exc)
        return None
    fn = getattr(mod, func_name, None)
    return fn if callable(fn) else None


async def _call(module: str, func_name: str, *args: Any, default: Any = None, **kwargs: Any) -> Any:
    fn = neighbor(module, func_name)
    if fn is None:
        return default
    result = fn(*args, **kwargs)
    if inspect.isawaitable(result):
        result = await result
    return default if result is None else result


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, Mapping):
        return obj.get(key, default)
    return getattr(obj, key, default)


# =========================================================================== создание / обновление дел


#: источник не сообщает просмотры (объявления OLX): без этого их дела всегда были бы в самом конце очереди
# TODO(вопрос): в 7.6 про неизвестные просмотры ничего нет, 100 — условное значение
UNKNOWN_VIEWS = 100


#: о канале сообщил сотрудник: самый сильный его пост инспектор видит первым (один, чтобы не вытеснять остальных)
REPORTED_BOOST = 1000


async def _reported(session: AsyncSession, post: Any) -> bool:
    channel = await _call("collector", "get_channel", session, _get(post, "channel_id")) if post is not None else None
    return _get(channel, "source") == "committee"


async def _reported_boost(session: AsyncSession, post: Any, score: int) -> int:
    """Прибавка к приоритету для самого сильного дела канала, о котором сообщил сотрудник."""
    if not await _reported(session, post):
        return 0
    open_cases = (Case.status.in_(OPEN_STATUSES), Case.priority >= REPORTED_BOOST)
    rows = list(await session.execute(select(Case.post_id, Case.score).where(*open_cases)))
    posts = await _posts_by_id(session, [r.post_id for r in rows])
    own, channel = _get(post, "id"), _get(post, "channel_id")
    rivals = [r for r in rows if r.post_id != own and _get(posts.get(r.post_id), "channel_id") == channel]
    if any(r.score >= score for r in rivals):
        return 0
    for r in rivals:  # нашлось дело сильнее: прежнее возвращается на обычное место
        usual = compute_priority(r.score, _get(posts[r.post_id], "views"))
        await session.execute(update(Case).where(Case.post_id == r.post_id).values(priority=usual))
    return REPORTED_BOOST


def compute_priority(score: float | int | None, views: int | None) -> float:
    """``priority = score × ln(views + 1)`` (раздел 7.6 ТЗ)."""
    if views is None:
        views = UNKNOWN_VIEWS
    return round(float(score or 0) * math.log(max(int(views), 0) + 1), 4)


async def _cluster_for_post(session: AsyncSession, post_id: int) -> int | None:
    try:
        ids = await _call("graph", "cluster_ids_for_post", session, post_id, default=[])
    except Exception as exc:  # noqa: BLE001 — кластер не обязателен для дела
        log.warning("graph.cluster_ids_for_post(%s) не удался: %s", post_id, type(exc).__name__)
        return None
    return int(ids[0]) if ids else None


async def upsert_from_signal(session: AsyncSession, signal: Any) -> CaseOut | None:
    """Создать или обновить дело по сигналу classificator (``SignalOut`` или dict ``{id, post_id, score, status}``).

    Зелёные сигналы дел не создают. Повторный вызов с тем же сигналом дублей не создаёт; сигнал старше
    записанного в деле дело не меняет. Решённое дело (confirmed/dismissed) статус не меняет.
    """
    status = _get(signal, "status")
    post_id = int(_get(signal, "post_id"))
    signal_id = _get(signal, "id")
    score = int(_get(signal, "score") or 0)
    existing = (await session.execute(select(Case).where(Case.post_id == post_id))).scalar_one_or_none()
    if status not in QUEUE_SIGNAL_STATUSES and existing is None:
        return None
    post = await _call("collector", "get_post", session, post_id)
    views = _get(post, "views")
    now = utcnow()
    boost = await _reported_boost(session, post, score) if status in QUEUE_SIGNAL_STATUSES else 0
    values = {
        "post_id": post_id,
        "signal_id": int(signal_id) if signal_id is not None else None,
        "score": score,
        "signal_status": status,
        "priority": compute_priority(score, views) + boost,
        "updated_at": now,
    }
    if existing is None:
        values["cluster_id"] = await _cluster_for_post(session, post_id)
    stmt = pg_insert(Case).values(status="new", created_at=now, **values)
    set_ = {k: stmt.excluded[k] for k in ("signal_id", "score", "signal_status", "priority", "updated_at")}
    stmt = stmt.on_conflict_do_update(
        index_elements=[Case.post_id],
        set_=set_,
        where=(Case.signal_id.is_(None))
        | (stmt.excluded.signal_id.is_(None))
        | (Case.signal_id <= stmt.excluded.signal_id),
    ).returning(Case.id)
    await session.execute(stmt)
    row = (
        await session.execute(select(Case).where(Case.post_id == post_id).execution_options(populate_existing=True))
    ).scalar_one()
    return CaseOut.model_validate(row)


async def upsert_from_flag(
    session: AsyncSession, post_id: int, signal_id: int | None, score: float | None
) -> CaseOut | None:
    """Обработка ``ad.flagged.v1``: сигнал берётся из classificator (если его нет — данные события, статус red)."""
    signal = await _call("classificator", "get_signal", session, signal_id) if signal_id is not None else None
    if signal is None:
        signal = {"id": signal_id, "post_id": post_id, "score": int(score or 0), "status": "red"}
    return await upsert_from_signal(session, signal)


async def set_cluster(session: AsyncSession, cluster_id: int, post_ids: Iterable[int]) -> int:
    """Записать ``cluster_id`` делам постов (``network.found.v1`` / ``cluster.updated.v1``). Возвращает число дел."""
    ids = [int(p) for p in post_ids if p is not None]
    if not ids:
        return 0
    res = await session.execute(
        update(Case)
        .where(Case.post_id.in_(ids), (Case.cluster_id.is_(None)) | (Case.cluster_id != cluster_id))
        .values(cluster_id=int(cluster_id), updated_at=utcnow())
    )
    return int(res.rowcount or 0)


async def mark_post_deleted(session: AsyncSession, post_id: int, at: datetime | None = None) -> bool:
    """Отметить в деле, что пост удалён из канала (``post.deleted.v1``). Повтор не меняет первую отметку."""
    res = await session.execute(
        update(Case)
        .where(Case.post_id == int(post_id), Case.post_deleted_at.is_(None))
        .values(post_deleted_at=at or utcnow(), updated_at=utcnow())
    )
    return bool(res.rowcount)


async def backfill_from_signals(session: AsyncSession, limit: int = 5000) -> int:
    """Создать дела для жёлтых/красных сигналов, у которых дела ещё нет (сиды/стенд, поднятый до cases)."""
    signals = await _call(
        "classificator", "list_signals", session, status=list(QUEUE_SIGNAL_STATUSES), limit=limit, default=[]
    )
    have = set((await session.execute(select(Case.post_id))).scalars())
    n = 0
    for sig in signals:
        if int(_get(sig, "post_id")) not in have:
            if await upsert_from_signal(session, sig) is not None:
                n += 1
    return n


# =========================================================================== чтение


async def get_case(session: AsyncSession, case_id: int) -> CaseOut | None:
    row = await session.get(Case, case_id)
    return CaseOut.model_validate(row) if row is not None else None


async def get_case_by_post(session: AsyncSession, post_id: int) -> CaseOut | None:
    row = (await session.execute(select(Case).where(Case.post_id == post_id))).scalar_one_or_none()
    return CaseOut.model_validate(row) if row is not None else None


def _parse_statuses(status: str | Sequence[str] | None) -> list[str]:
    if status is None:
        return []
    items = [status] if isinstance(status, str) else list(status)
    out: list[str] = []
    for item in items:
        for s in str(item).split(","):
            s = s.strip()
            if not s or s == "all":
                continue
            if s == "open":
                out.extend(OPEN_STATUSES)
            elif s in CASE_STATUSES:
                out.append(s)
            else:
                raise ValueError(f"Статус дела: {', '.join(CASE_STATUSES)}, open или all")
    return list(dict.fromkeys(out))


async def _rule_info(session: AsyncSession, rule_ids: Iterable[int | None]) -> dict[int, Any]:
    ids = list(dict.fromkeys(int(r) for r in rule_ids if r is not None))
    if not ids:
        return {}
    rules = await _call("knowledge", "get_rules", session, ids, default=[])
    return {int(_get(r, "id")): r for r in rules}


def _feature_title(feature: Any, rules: Mapping[int, Any]) -> str:
    rule = rules.get(_get(feature, "rule_id")) if _get(feature, "rule_id") is not None else None
    title = _get(_get(feature, "details") or {}, "reason") or _get(rule, "title")
    code = str(_get(feature, "code") or "")
    return str(title) if title else FEATURE_TITLES.get(code, code)


class _Channels:
    """Кэш каналов collector в пределах одного запроса."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.cache: dict[int, Any] = {}

    async def title(self, channel_id: int | None) -> str | None:
        if channel_id is None:
            return None
        if channel_id not in self.cache:
            self.cache[channel_id] = await _call("collector", "get_channel", self.session, channel_id)
        return _get(self.cache[channel_id], "title")


async def _posts_by_id(session: AsyncSession, ids: Iterable[int]) -> dict[int, Any]:
    wanted = list(dict.fromkeys(int(i) for i in ids))
    if not wanted:
        return {}
    posts = await _call("collector", "get_posts", session, wanted, default=None)
    if posts is None:
        posts = [p for p in [await _call("collector", "get_post", session, i) for i in wanted] if p is not None]
    return {int(_get(p, "id")): p for p in posts}


def _preview(text: str | None) -> str:
    t = re.sub(r"\s+", " ", text or "").strip()
    t = mask_phones_for_display(t)
    return t if len(t) <= PREVIEW_LEN else t[: PREVIEW_LEN - 1].rstrip() + "…"


async def list_clean(session: AsyncSession, limit: int = 60) -> list[QueueItem]:
    """Свежие посты, в которых система не нашла нарушений (зелёные). Дел по ним нет — только просмотр."""
    signals = await _call("classificator", "list_signals", session, status="green", limit=1000, newest=True, default=[])
    posts = await _posts_by_id(session, [int(_get(s, "post_id")) for s in signals or []])
    # канал, у которого есть подозрительные посты, в разделе «В порядке» сбивает с толку
    bad_ids = select(Case.post_id).where(Case.signal_status != "green", Case.status != "dismissed")
    bad = await _posts_by_id(session, [int(x) for x in (await session.execute(bad_ids)).scalars()])
    suspicious = {_get(p, "username") for p in bad.values()}
    channels = _Channels(session)
    out: list[QueueItem] = []
    for s in signals or []:
        post = posts.get(int(_get(s, "post_id")))
        if post is None or not (_get(post, "text_raw") or _get(post, "media")) or _get(post, "username") in suspicious:
            continue
        media = list(_get(post, "media") or [])
        out.append(
            QueueItem(
                post_id=int(_get(post, "id")),
                channel=_get(post, "username"),
                channel_title=await channels.title(_get(post, "channel_id")),
                published_at=_get(post, "published_at"),
                text_preview=_preview(_get(post, "text_raw")),
                score=int(_get(s, "score") or 0),
                signal_status="green",
                views=_get(post, "views"),
                thumb_sha256=media[0] if media else None,
                signal_id=_get(s, "id"),
            )
        )
    # сначала посты совсем без признаков, среди них — самые новые
    out.sort(key=lambda x: (x.score > 0, -(x.published_at.timestamp() if x.published_at else 0)))
    return out[:limit]


async def list_queue(
    session: AsyncSession,
    status: str | Sequence[str] | None = None,
    min_score: int | float | None = None,
    limit: int = 100,
    offset: int = 0,
    signal_status: str | None = None,
) -> list[QueueItem]:
    """Очередь инспектора: дела по убыванию priority (затем балла). ``status``: статус(ы) дела, ``open``, ``all``."""
    statuses = _parse_statuses(status)
    stmt = select(Case)
    if statuses:
        stmt = stmt.where(Case.status.in_(statuses))
    if min_score is not None:
        stmt = stmt.where(Case.score >= min_score)
    if signal_status:
        stmt = stmt.where(Case.signal_status == signal_status)
    else:  # подозрение снято пересчётом — инспектору такое новое дело не нужно (в очереди жёлтые и красные, 7.4)
        stmt = stmt.where((Case.signal_status != "green") | (Case.status != "new"))
    stmt = stmt.order_by(Case.priority.desc(), Case.score.desc(), Case.id.desc())
    stmt = stmt.limit(max(1, min(int(limit), 1000))).offset(max(0, int(offset)))
    rows = list((await session.execute(stmt)).scalars())
    if not rows:
        return []
    posts = await _posts_by_id(session, [r.post_id for r in rows])
    signals: dict[int, Any] = {}
    for r in rows:
        if r.signal_id is not None:
            sig = await _call("classificator", "get_signal", session, r.signal_id)
            if sig is not None:
                signals[r.id] = sig
    rules = await _rule_info(
        session, [_get(f, "rule_id") for s in signals.values() for f in (_get(s, "features") or [])]
    )
    channels = _Channels(session)
    out: list[QueueItem] = []
    for r in rows:
        post = posts.get(r.post_id)
        sig = signals.get(r.id)
        media = list(_get(post, "media") or [])
        features = [
            FeatureBrief(code=str(_get(f, "code")), title=_feature_title(f, rules), weight=int(_get(f, "weight") or 0))
            for f in (_get(sig, "features") or [])
        ]
        out.append(
            QueueItem(
                case_id=r.id,
                post_id=r.post_id,
                channel=_get(post, "username"),
                channel_title=await channels.title(_get(post, "channel_id")),
                published_at=_get(post, "published_at"),
                text_preview=_preview(_get(post, "text_raw")),
                score=int(_get(sig, "score", r.score) or 0),
                signal_status=_get(sig, "status", r.signal_status),
                case_status=r.status,  # type: ignore[arg-type]
                priority=r.priority,
                views=_get(post, "views"),
                features=features,
                cluster_id=r.cluster_id,
                thumb_sha256=media[0] if media else None,
                signal_id=r.signal_id,
                assignee=r.assignee,
                post_deleted=r.post_deleted_at is not None or _get(post, "deleted_to") is not None,
                created_at=r.created_at,
                reported=await _reported(session, post),
            )
        )
    return out


async def list_cases_between(session: AsyncSession, from_: datetime, to: datetime) -> list[CaseOut]:
    """Дела, созданные в интервале ``[from_, to)`` (отчёты integrator)."""
    stmt = select(Case).where(Case.created_at >= from_, Case.created_at < to).order_by(Case.id)
    return [CaseOut.model_validate(r) for r in (await session.execute(stmt)).scalars()]


async def list_decisions(session: AsyncSession, case_id: int) -> list[DecisionOut]:
    stmt = select(Decision).where(Decision.case_id == case_id).order_by(Decision.decided_at, Decision.id)
    return [DecisionOut.model_validate(r) for r in (await session.execute(stmt)).scalars()]


async def list_evidence(session: AsyncSession, case_id: int) -> list[EvidenceOut]:
    stmt = select(Evidence).where(Evidence.case_id == case_id).order_by(Evidence.id)
    return [EvidenceOut.model_validate(r) for r in (await session.execute(stmt)).scalars()]


async def stats(session: AsyncSession) -> CaseStats:
    by_status = {s: 0 for s in CASE_STATUSES}
    for st, n in (await session.execute(select(Case.status, func.count()).group_by(Case.status))).all():
        by_status[st] = int(n)
    by_signal: dict[str, int] = {}
    for st, n in (await session.execute(select(Case.signal_status, func.count()).group_by(Case.signal_status))).all():
        by_signal[st or "unknown"] = int(n)
    total = sum(by_status.values())
    return CaseStats(
        total=total,
        by_status=by_status,
        by_signal_status=by_signal,
        open=by_status["new"] + by_status["in_review"],
        decided=by_status["confirmed"] + by_status["dismissed"],
    )


# =========================================================================== карточка


def locate(text: str | None, fragment: str | None) -> tuple[int, int] | None:
    """Смещения фрагмента в тексте поста (без учёта регистра) или None."""
    if not text or not fragment:
        return None
    m = re.search(re.escape(fragment.strip()), text, flags=re.IGNORECASE)
    return (m.start(), m.end()) if m and fragment.strip() else None


def _span(text: str | None, fragment: str | None, start: Any, end: Any) -> tuple[int | None, int | None]:
    """Диапазон фрагмента: свой (если согласован с текстом), иначе поиск фрагмента, иначе свой как есть."""
    valid = text is not None and isinstance(start, int) and isinstance(end, int) and 0 <= start < end <= len(text)
    if valid and fragment and text[start:end].casefold() == fragment.casefold():  # type: ignore[index]
        return start, end
    found = locate(text, fragment)
    if found:
        return found
    if valid:
        return start, end
    return None, None


def _feature_card(feature: Any, text: str | None, rules: Mapping[int, Any]) -> FeatureCard:
    source = str(_get(feature, "source") or "text")
    fragment = str(_get(feature, "fragment") or "")
    matches_raw = list(_get(feature, "matches") or [])
    matches: list[FeatureMatchCard] = []
    for m in matches_raw:
        msrc = str(_get(m, "source") or "text")
        mfrag = str(_get(m, "fragment") or "")
        ms, me = _span(text, mfrag, _get(m, "start"), _get(m, "end")) if msrc == "text" else (None, None)
        matches.append(
            FeatureMatchCard(
                fragment=mfrag,
                source=msrc,
                bbox=_get(m, "bbox"),
                media_sha256=_get(m, "media_sha256"),
                start=ms,
                end=me,
            )
        )
    start = end = None
    if source == "text":
        own = next((m for m in matches if m.source == "text" and m.fragment == fragment and m.start is not None), None)
        if own is not None:
            start, end = own.start, own.end
        else:
            start, end = _span(text, fragment, None, None)
    rule = rules.get(_get(feature, "rule_id")) if _get(feature, "rule_id") is not None else None
    return FeatureCard(
        code=str(_get(feature, "code")),
        title=_feature_title(feature, rules),
        weight=int(_get(feature, "weight") or 0),
        rule_id=_get(feature, "rule_id"),
        fragment=fragment,
        source=source,
        bbox=_get(feature, "bbox"),
        media_sha256=_get(feature, "media_sha256"),
        start=start,
        end=end,
        legal_text_id=_get(rule, "legal_text_id"),
        matches=matches,
    )


async def _similar(session: AsyncSession, post_id: int) -> list[SimilarCard]:
    try:
        rows = list(await _call("smart_search", "similar_posts", session, post_id, SIMILAR_LIMIT, default=[]))
    except Exception as exc:  # noqa: BLE001
        log.warning("smart_search.similar_posts(%s) не удался: %s", post_id, type(exc).__name__)
        return []
    posts = await _posts_by_id(session, [int(_get(r, "post_id")) for r in rows])
    out = []
    for r in rows:
        pid = int(_get(r, "post_id"))
        media = list(_get(posts.get(pid), "media") or [])
        out.append(
            SimilarCard(
                post_id=pid,
                channel=_get(r, "username") or _get(posts.get(pid), "username"),
                similarity=float(_get(r, "similarity") or 0),
                kind=str(_get(r, "kind") or ""),
                published_at=_get(r, "published_at") or _get(posts.get(pid), "published_at"),
                thumb_sha256=media[0] if media else None,
                level=_get(r, "level"),
                url=_get(r, "permalink") or _get(posts.get(pid), "permalink"),
            )
        )
    return out


async def _cluster(session: AsyncSession, cluster_id: int | None, post_id: int) -> ClusterCard | None:
    try:
        if cluster_id is not None:
            detail = await _call("graph", "get_cluster", session, cluster_id)
        else:
            detail = await _call("graph", "get_cluster_for_post", session, post_id)
    except Exception as exc:  # noqa: BLE001
        log.warning("graph: кластер поста %s недоступен: %s", post_id, type(exc).__name__)
        return None
    if detail is None:
        return None
    members = []
    for node in _get(detail, "nodes") or []:
        type_ = str(_get(node, "type"))
        roles = list(_get(node, "roles") or [])
        if type_ == "phone_hash":
            value = _get(node, "label") or "+998 ** ***-**-**"  # хеш не показываем, только маску
        else:
            value = str(_get(node, "value"))
        members.append(ClusterMemberCard(type=type_, value=str(value), role=roles[0] if roles else None, roles=roles))
    return ClusterCard(
        id=int(_get(detail, "id")),
        confidence=float(_get(detail, "confidence") or 0),
        roles=dict(_get(detail, "roles") or {}),
        hypotheses={k: float(v) for k, v in (_get(detail, "hypotheses") or {}).items()},
        members=members,
        top_hypothesis=_get(detail, "top_hypothesis"),
        channels=list(_get(detail, "channels") or []),
    )


async def _domains(session: AsyncSession, post_id: int) -> list[DomainCard]:
    try:
        ev = await _call("graph", "get_post_evidence", session, post_id)
    except Exception as exc:  # noqa: BLE001
        log.warning("graph.get_post_evidence(%s) не удался: %s", post_id, type(exc).__name__)
        return []
    names = list(dict.fromkeys([*(_get(ev, "final_domains") or []), *(_get(ev, "domains") or [])]))
    out = []
    for name in names:
        d = await _call("graph", "get_domain", session, name)
        out.append(
            DomainCard(
                domain=str(_get(d, "domain") or name),
                status=_get(d, "status"),
                trackers=list(_get(d, "trackers") or []),
                redirect_chain=list(_get(d, "redirect_chain") or []),
                screenshot_sha256=_get(d, "screenshot_sha256"),
                mirror_of=_get(d, "mirror_of"),
            )
        )
    return out


async def get_case_card(session: AsyncSession, case_id: int) -> CaseCard | None:
    """Карточка дела: пост, сигнал с признаками и фрагментами, цитаты законов, похожие, кластер, домены, решения."""
    row = await session.get(Case, case_id)
    if row is None:
        return None
    post = await _call("collector", "get_post", session, row.post_id)
    raw_text = _get(post, "text_raw")
    text = mask_phones_for_display(raw_text) if raw_text else raw_text
    post_card = None
    if post is not None:
        post_card = PostCard(
            id=int(_get(post, "id")),
            channel=_get(post, "username"),
            channel_title=await _Channels(session).title(_get(post, "channel_id")),
            url=_get(post, "permalink"),
            published_at=_get(post, "published_at"),
            text=text,
            views=_get(post, "views"),
            has_reklama_mark=bool(_get(post, "has_reklama_mark", False)),
            links=list(_get(post, "links") or []),
            media=list(_get(post, "media") or []),
            message_id=_get(post, "message_id"),
            html_sha256=_get(post, "text_html_sha256"),
            deleted=row.post_deleted_at is not None or _get(post, "deleted_to") is not None,
        )

    signal = None
    if row.signal_id is not None:
        signal = await _call("classificator", "get_signal", session, row.signal_id)
    if signal is None:
        signal = await _call("classificator", "get_latest_signal", session, row.post_id)
    features = list(_get(signal, "features") or [])
    rule_ids = [_get(f, "rule_id") for f in features]
    rules = await _rule_info(session, rule_ids)
    signal_card = None
    if signal is not None:
        signal_card = SignalCard(
            id=int(_get(signal, "id")),
            score=int(_get(signal, "score") or 0),
            status=str(_get(signal, "status")),
            rule_set_version=int(_get(signal, "rule_set_version") or 0),
            features=[_feature_card(f, text, rules) for f in features],
            created_at=_get(signal, "created_at"),
        )

    legal = await _call(
        "knowledge", "get_legal_texts_for_rules", session, [r for r in rule_ids if r is not None], default={}
    )
    seen: set[int] = set()
    legal_texts = []
    for lt in legal.values():
        lid = int(_get(lt, "id"))
        if lid in seen:
            continue
        seen.add(lid)
        legal_texts.append(
            LegalTextCard(
                id=lid,
                law=str(_get(lt, "law")),
                article=str(_get(lt, "article")),
                part=_get(lt, "part"),
                text=str(_get(lt, "text")),
                url=str(_get(lt, "url")),
            )
        )

    decisions = [
        DecisionCard(
            decision=d.decision, reason=d.reason, decided_by=d.decided_by, decided_at=d.decided_at, rule_ids=d.rule_ids
        )
        for d in await list_decisions(session, case_id)
    ]
    return CaseCard(
        case=CaseHeader(
            id=row.id,
            status=row.status,  # type: ignore[arg-type]
            priority=row.priority,
            created_at=row.created_at,
            assignee=row.assignee,
            post_id=row.post_id,
            signal_id=row.signal_id,
            cluster_id=row.cluster_id,
            score=row.score,
            signal_status=row.signal_status,
            post_deleted_at=row.post_deleted_at,
            updated_at=row.updated_at,
        ),
        post=post_card,
        signal=signal_card,
        legal_texts=legal_texts,
        similar=await _similar(session, row.post_id),
        cluster=await _cluster(session, row.cluster_id, row.post_id),
        domains=await _domains(session, row.post_id),
        decisions=decisions,
    )


# =========================================================================== действия инспектора


async def take_case(session: AsyncSession, case_id: int, user: str) -> CaseOut | None:
    """Взять дело в работу: ``new`` → ``in_review``, ``assignee`` = пользователь."""
    row = await session.get(Case, case_id)
    if row is None:
        return None
    if row.status == "new":
        row.status = "in_review"
    row.assignee = user
    row.updated_at = utcnow()
    await session.flush()
    return CaseOut.model_validate(row)


async def decide(
    session: AsyncSession,
    case_id: int,
    decision: str,
    reason: str,
    decided_by: str,
    rule_ids: Sequence[int] | None = None,
) -> DecisionResult | None:
    """Решение инспектора по делу: строка ``decisions``, метка в classificator, событие ``case.<decision>.v1``.

    None — дела нет. ``ValueError`` — неверное решение или пустая причина.
    """
    if decision not in ("confirmed", "dismissed"):
        raise ValueError("Решение должно быть confirmed или dismissed")
    reason = (reason or "").strip()
    if not reason:
        raise ValueError("Причина решения обязательна")
    user = (decided_by or "").strip()
    if not user:
        raise ValueError("Не указан пользователь, принявший решение")
    row = await session.get(Case, case_id)
    if row is None:
        return None
    signal_id = row.signal_id
    if signal_id is None:
        latest = await _call("classificator", "get_latest_signal", session, row.post_id)
        signal_id = int(_get(latest, "id")) if latest is not None else None
    now = utcnow()
    dec = Decision(
        case_id=row.id,
        decision=decision,
        reason=reason,
        rule_ids=[int(r) for r in (rule_ids or [])],
        decided_by=user,
        decided_at=now,
    )
    session.add(dec)
    row.status = decision
    row.assignee = row.assignee or user
    row.signal_id = signal_id
    row.updated_at = now
    await session.flush()

    label_id = None
    add_label = neighbor("classificator", "add_label")
    if add_label is not None:
        label = await add_label(session, row.post_id, decision, user, case_id=row.id, reason=reason)
        label_id = _get(label, "id")
    else:  # pragma: no cover — classificator есть в сборке
        log.warning("classificator.service.add_label недоступен — метка по делу %s не записана", row.id)

    await publish(
        session,
        CASE_CONFIRMED if decision == "confirmed" else CASE_DISMISSED,
        f"case/{row.id}",
        {
            "case_id": row.id,
            "post_id": row.post_id,
            "signal_id": signal_id if signal_id is not None else 0,
            "decision": decision,
            "decided_by": user,
            "decided_at": now,
        },
    )
    return DecisionResult(case=CaseOut.model_validate(row), decision=DecisionOut.model_validate(dec), label_id=label_id)
