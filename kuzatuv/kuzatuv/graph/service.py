"""Публичные функции модуля graph (раздел 7.5 ТЗ) — единственный вход для соседей.

Соседи (classificator, cases, integrator) вызывают:

| Функция | Что даёт |
|---|---|
| ``get_post_evidence(s, post_id)`` | улики поста: домены, боты, промокоды, хеши/маски телефонов, трекеры |
| ``is_blocked_or_mirror(s, domain)`` | домен заблокирован (в т.ч. ``blocked_but_active``) или зеркало |
| ``domain_status(s, domain)`` / ``get_domain(s, domain)`` | статус / карточка домена |
| ``channels_count_for_entity(s, type, value)`` | в скольких каналах встречается промокод/бот/домен/трекер/телефон |
| ``get_cluster_for_post(s, post_id)`` / ``get_cluster(s, id)`` / ``list_clusters(s, min_confidence)`` | сети |
| ``get_cluster_domains(s, cluster_id)`` | домены кластера (для карточки дела) |
| ``list_domains(s, status)`` | домены по статусу |
| ``import_blocked_domains(s, rows)`` | импорт заблокированных доменов (для integrator и сидов) → отчёт |

Конвейер (обработчики событий) вызывает ``ingest_post`` (накопление улик на ``post.captured.v1``),
``expand_and_cluster`` (затравка ``ad.flagged.v1``: BFS → union-find → Louvain → роли → гипотезы → зеркала →
черновики запросов → события) и ``add_creative_edge`` (``creative.grouped.v1``).
Черновик запроса в платёжную систему инспектор создаёт вручную: ``draft_payment_request(s, cluster_id, target)``.

Транзакцией владеет вызывающий: функции не делают commit/rollback, только flush.
"""

from __future__ import annotations

import asyncio
import csv
import importlib
import io
import logging
import os
import re
import string
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from datetime import date, datetime, timedelta
from pathlib import Path
from types import ModuleType
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from kuzatuv.core.blob import get_blob_store
from kuzatuv.core.db import utcnow
from kuzatuv.core.events import (
    CLUSTER_UPDATED,
    DOMAIN_STATUS_CHANGED,
    NETWORK_FOUND,
    SOURCE_DISCOVERED,
    OutboxEvent,
    publish,
)
from kuzatuv.core.security import hash_phone, mask_phones_in_text, redact

from . import algo, evidence
from .algo import ALGO_VERSION, EVIDENCE_WEIGHTS, ClusterAnalysis, EdgeInfo, NodeInfo
from .models import DOMAIN_STATUSES, NODE_TYPES, Cluster, ClusterMember, Domain, Edge, LinkResolution, Node, Request
from .resolver import Resolution, resolve_url
from .schemas import ClusterDetail as ClusterDetail
from .schemas import ClusterSummary as ClusterSummary
from .schemas import DomainOut as DomainOut
from .schemas import EdgeOut as EdgeOut
from .schemas import ImportReport as ImportReport
from .schemas import NodeOut as NodeOut
from .schemas import PairOut as PairOut
from .schemas import PostEvidence as PostEvidence
from .schemas import RejectedRow as RejectedRow
from .schemas import RequestOut as RequestOut

log = logging.getLogger(__name__)

#: Заблокированные статусы: зеркала ищутся по общему трекеру с ними
BLOCKED_STATUSES = ("blocked", "blocked_but_active")
#: Статусы в выгрузке блок-листа по умолчанию
EXPORT_STATUSES = ("blocked", "blocked_but_active", "mirror", "requested")
#: Повторно открывать ссылку не чаще (кэш link_resolutions)
LINK_RECHECK = timedelta(hours=int(os.environ.get("KUZATUV_GRAPH_LINK_RECHECK_HOURS", "24")))
#: OCR картинок для улик (7.5: «из OCR»). 0 — выключить (например, на слабой машине).
OCR_ENABLED = os.environ.get("KUZATUV_GRAPH_OCR", "1") not in {"0", "false", "no"}
#: Показывать маску телефона в API. TODO(вопрос) 12-3: можно ли показывать маскированные телефоны в графе?
#: Если ментор скажет «нет» — False, и вместо маски будет «телефон скрыт» (одно место в коде).
SHOW_PHONE_MASK = True
PHONE_HIDDEN_LABEL = "телефон скрыт"
#: Минимальное сходство для улики «креатив» (≥ 88) и «тот же текст» (MinHash ≥ 0.8), раздел 7.2/7.5
CREATIVE_MIN_SIMILARITY = 0.88
TEXT_MIN_SIMILARITY = 0.8
REQUEST_TEMPLATES_DIR = Path(
    os.environ.get("KUZATUV_REQUEST_TEMPLATES", Path(__file__).resolve().parents[2] / "data/seeds/requests")
)
_DOMAIN_RE = re.compile(r"^(?=.{4,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9-]{2,63}$")
_USERNAME_RE = re.compile(r"^[a-z][a-z0-9_]{3,31}$")

ADDRESSEE_TITLES = {
    "telegram": "Telegram (администрация платформы)",
    "registrar": "Регистратор домена",
    "hosting": "Хостинг-провайдер",
    "payment": "Платёжная система",
}

#: Статусы доменов по-русски — для черновиков запросов (раздел 0 п. 5: тексты на русском)
DOMAIN_STATUS_TITLES = {
    "new": "новый",
    "mirror": "зеркало",
    "requested": "запрошена блокировка",
    "blocked": "заблокирован",
    "blocked_but_active": "заблокирован, но отвечает",
}


# --------------------------------------------------------------------------- соседи (только через service)


def _neighbor(module: str) -> ModuleType | None:
    """``kuzatuv.<module>.service`` или ``None``, если модуль ещё не готов."""
    try:
        return importlib.import_module(f"kuzatuv.{module}.service")
    except ModuleNotFoundError:
        return None


async def _get_post(session: AsyncSession, post_id: int) -> Any:
    collector = _neighbor("collector")
    if collector is None:
        return None
    return await collector.get_post(session, post_id)


async def _channel_known(session: AsyncSession, username: str) -> bool:
    collector = _neighbor("collector")
    if collector is None:
        return True  # не можем проверить — не публикуем
    return await collector.get_channel_by_username(session, username) is not None


#: нарушения оформления у обычных компаний: сами по себе они не строят сеть и не ведут к письмам о блокировке сайта
FORMAL_SIGNALS = frozenset({"zero_installment", "credit_no_warning", "no_reklama_mark", "foreign_price", "obfuscation"})


def _signal_codes(signal: Any) -> set[str] | None:
    """Коды признаков сигнала; ``None`` — неизвестны."""
    features = signal.get("features") if isinstance(signal, Mapping) else getattr(signal, "features", None)
    if features is None:
        return None
    return {str(f.get("code") if isinstance(f, Mapping) else getattr(f, "code", "")) for f in features}


async def starts_network(session: AsyncSession, post_id: int) -> bool:
    """Строить ли сеть от красного поста. Без данных классификатора — да, как в 7.5 ТЗ."""
    getter = getattr(_neighbor("classificator"), "get_latest_signal", None)
    signal = await getter(session, post_id) if getter is not None else None
    codes = _signal_codes(signal) if signal is not None else None
    return codes is None or bool(codes - FORMAL_SIGNALS)


async def _blockable(session: AsyncSession, node_ids: Sequence[int]) -> set[int]:
    """Сайты и боты из постов, где есть что-то кроме нарушений оформления."""
    getter = getattr(_neighbor("classificator"), "get_latest_signals", None)
    if getter is None or not node_ids:
        return set(node_ids)
    rows = (
        await session.execute(
            select(Edge.dst_node, Edge.post_id).where(Edge.dst_node.in_(node_ids), Edge.post_id.is_not(None)).distinct()
        )
    ).all()
    signals = await getter(session, sorted({int(p) for _, p in rows}))
    if not signals:  # посты ещё не оценены
        return set(node_ids)
    serious = {pid for pid, sig in signals.items() if (_signal_codes(sig) or set()) - FORMAL_SIGNALS}
    return {int(n) for n, p in rows if int(p) in serious}


async def _post_is_red(session: AsyncSession, post_id: int) -> bool:
    classificator = _neighbor("classificator")
    getter = getattr(classificator, "get_latest_signal", None) if classificator else None
    if getter is None:
        return False
    try:
        signal = await getter(session, post_id)
    except Exception:  # noqa: BLE001 — сосед не должен ронять кластеризацию
        log.exception("classificator.get_latest_signal(%s) завершился ошибкой", post_id)
        return False
    if signal is None:
        return False
    status = signal.get("status") if isinstance(signal, Mapping) else getattr(signal, "status", None)
    return status == "red"


async def _ocr_text(media: Sequence[str]) -> str:
    """Текст картинок поста (OCR через inference). Ошибки и отсутствие движка — пустая строка."""
    if not OCR_ENABLED or not media:
        return ""
    inference = _neighbor("inference")
    if inference is None:
        return ""
    store = get_blob_store()
    parts: list[str] = []
    for sha in media:
        try:
            data = await store.get(sha)
            words = await asyncio.to_thread(inference.ocr, data)
            parts.append(inference.ocr_text(words))
        except Exception as exc:  # noqa: BLE001 — OCR необязателен для улик
            log.warning("OCR картинки %s не выполнен: %s", sha[:12], redact(str(exc))[:200])
    return "\n".join(p for p in parts if p)


# --------------------------------------------------------------------------- узлы, рёбра, домены


def _phone_label(mask: str | None) -> str | None:
    if mask is None:
        return None
    return mask if SHOW_PHONE_MASK else PHONE_HIDDEN_LABEL


async def _upsert_node(session: AsyncSession, type_: str, value: str, label: str | None = None) -> int:
    if type_ not in NODE_TYPES:
        raise ValueError(f"Недопустимый тип узла: {type_}")
    stmt = pg_insert(Node).values(type=type_, value=value, label=label)
    stmt = stmt.on_conflict_do_update(
        index_elements=[Node.type, Node.value],
        set_={"label": func.coalesce(stmt.excluded.label, Node.label)},
    ).returning(Node.id)
    return int((await session.execute(stmt)).scalar_one())


async def _upsert_edge(
    session: AsyncSession,
    src: int,
    dst: int,
    evidence_type: str,
    *,
    weight: float | None = None,
    post_id: int | None = None,
    seen_at: datetime | None = None,
    detail: dict[str, Any] | None = None,
) -> None:
    w = EVIDENCE_WEIGHTS.get(evidence_type, 0.0) if weight is None else weight
    stmt = pg_insert(Edge).values(
        src_node=src, dst_node=dst, evidence=evidence_type, weight=w, post_id=post_id, seen_at=seen_at, detail=detail
    )
    stmt = stmt.on_conflict_do_update(
        constraint="uq_edges_src_node_dst_node_evidence_post_id",
        set_={
            "weight": stmt.excluded.weight,
            "seen_at": func.coalesce(stmt.excluded.seen_at, Edge.seen_at),
            "detail": func.coalesce(stmt.excluded.detail, Edge.detail),
        },
    )
    await session.execute(stmt)


async def _get_domain_row(session: AsyncSession, domain: str) -> Domain | None:
    return await session.get(Domain, domain)


async def _ensure_domain(session: AsyncSession, domain: str) -> Domain:
    row = await _get_domain_row(session, domain)
    if row is None:
        await session.execute(pg_insert(Domain).values(domain=domain, status="new").on_conflict_do_nothing())
        await session.flush()
        row = await _get_domain_row(session, domain)
        assert row is not None
    return row


async def set_domain_status(
    session: AsyncSession,
    domain: str,
    new_status: str,
    *,
    mirror_of: str | None = None,
    reason: str | None = None,
    source: str | None = None,
    blocked_at: date | None = None,
) -> bool:
    """Сменить статус домена; при смене — событие ``domain.status_changed.v1``. ``True`` — статус изменился."""
    if new_status not in DOMAIN_STATUSES:
        raise ValueError(f"Недопустимый статус домена: {new_status}")
    name = evidence.normalize_domain(domain)
    if not name:
        raise ValueError("Некорректный домен")
    row = await _get_domain_row(session, name)
    old_status: str | None = row.status if row is not None else None
    if row is None:
        session.add(Domain(domain=name, status=new_status))
        await session.flush()
        row = await _get_domain_row(session, name)
        assert row is not None
    row.status = new_status
    if mirror_of is not None:
        row.mirror_of = mirror_of
    if reason is not None:
        row.reason = reason
    if source is not None:
        row.source = source
    if blocked_at is not None:
        row.blocked_at = blocked_at
    row.updated_at = utcnow()
    await session.flush()
    if old_status == new_status:
        return False
    await publish(
        session,
        DOMAIN_STATUS_CHANGED,
        f"domain/{name}",
        {"domain": name, "old_status": old_status, "new_status": new_status, "mirror_of": row.mirror_of},
    )
    return True


async def refresh_mirrors(session: AsyncSession, domains: Iterable[str] | None = None) -> list[str]:
    """Зеркала (7.5 п. 9): домен с общим трекером с заблокированным → ``status='mirror'``.

    Домены в статусах ``requested``/``blocked*`` не трогаются. ``domains`` — проверить только эти домены
    (если среди них есть заблокированный — проверяются все). Возвращает новые зеркала.
    """
    only: set[str] | None = None
    if domains is not None:
        only = {d for d in domains if d}
        if not only:
            return []
        touched_blocked = (
            await session.execute(
                select(func.count()).where(Domain.domain.in_(only), Domain.status.in_(BLOCKED_STATUSES))
            )
        ).scalar_one()
        if touched_blocked:
            only = None
    blocked = (await session.execute(select(Domain).where(Domain.status.in_(BLOCKED_STATUSES)))).scalars().all()
    tracker_owner: dict[str, str] = {}
    for row in sorted(blocked, key=lambda r: r.domain):
        for tracker in row.trackers or []:
            tracker_owner.setdefault(tracker, row.domain)
    if not tracker_owner:
        return []
    stmt = select(Domain).where(Domain.status.in_(("new", "mirror")))
    if only is not None:
        stmt = stmt.where(Domain.domain.in_(only))
    candidates = (await session.execute(stmt)).scalars().all()
    found: list[str] = []
    for row in sorted(candidates, key=lambda r: r.domain):
        shared = sorted(t for t in (row.trackers or []) if t in tracker_owner)
        if not shared:
            continue
        parent = tracker_owner[shared[0]]
        if row.status == "mirror" and row.mirror_of == parent:
            continue
        changed = await set_domain_status(session, row.domain, "mirror", mirror_of=parent)
        if changed:
            found.append(row.domain)
            log.info("Домен %s — зеркало заблокированного %s (общий трекер %s)", row.domain, parent, shared[0])
    return found


# --------------------------------------------------------------------------- разрешение ссылок (кэш)


async def _site_already_rendered(session: AsyncSession, url: str) -> bool:
    """Сайт уже открывали в песочнице, и он остался на своём домене.

    Страницы обычных сайтов (новости, магазины) песочница открывает по 10–15 с каждую и находит те же трекеры.
    Сокращатели и прокладки сюда не попадают: они уводят на чужой домен, для них песочница нужна всегда.
    """
    domain = evidence.domain_of(url)
    if not domain:
        return False
    rows = (
        await session.execute(
            select(LinkResolution.url, LinkResolution.final_url).where(
                LinkResolution.via == "sandbox",
                LinkResolution.http_status < 400,
                LinkResolution.checked_at >= utcnow() - LINK_RECHECK,
                LinkResolution.url.contains(domain, autoescape=True),
            )
        )
    ).all()
    same_site = [evidence.domain_of(f or "") == domain for u, f in rows if evidence.domain_of(u) == domain]
    return bool(same_site) and all(same_site)


async def _resolve_cached(session: AsyncSession, url: str) -> tuple[Resolution, str | None]:
    """Разрешить ссылку (или взять из кэша ``link_resolutions``); вернуть итог и sha256 скриншота."""
    key = mask_phones_in_text(url)
    cached = await session.get(LinkResolution, key)
    if cached is not None and cached.checked_at >= utcnow() - LINK_RECHECK:
        resolution = Resolution(
            url=cached.url,
            final_url=cached.final_url,
            redirect_chain=list(cached.redirect_chain or []),
            trackers={k: list(v) for k, v in (cached.trackers or {}).items()},
            via=cached.via,
            http_status=cached.http_status,
            error=cached.error,
        )
        return resolution, cached.screenshot_sha256
    sites_enabled = getattr(_neighbor("collector"), "is_source_enabled", None)
    if sites_enabled is not None and not await sites_enabled(session, "sites"):
        return Resolution(url=key, via="skipped", error="Проверка сайтов выключена в «Источниках»"), None
    res = await resolve_url(url, use_sandbox=not await _site_already_rendered(session, url))
    screenshot_sha: str | None = None
    if res.screenshot_png:
        screenshot_sha = await get_blob_store().put(res.screenshot_png, "image/png")
    values = {
        "url": key,
        "final_url": res.final_url,
        "redirect_chain": res.redirect_chain,
        "trackers": res.trackers,
        "via": res.via,
        "http_status": res.http_status,
        "screenshot_sha256": screenshot_sha,
        "error": res.error,
        "checked_at": utcnow(),
    }
    stmt = pg_insert(LinkResolution).values(**values)
    stmt = stmt.on_conflict_do_update(index_elements=[LinkResolution.url], set_={k: v for k, v in values.items()})
    await session.execute(stmt)
    res.screenshot_png = None
    return res, screenshot_sha


async def _apply_resolution(session: AsyncSession, res: Resolution, screenshot_sha: str | None) -> list[str]:
    """Обновить строки ``graph.domains`` по итогу разрешения; вернуть домены цепочки (для улик)."""
    now = utcnow()
    chain_domains: list[str] = []
    for url in res.redirect_chain:
        d = evidence.domain_of(url)
        if d and d not in chain_domains:
            chain_domains.append(d)
    final = res.final_domain
    for d in chain_domains:
        if not evidence.is_evidence_domain(d):
            continue
        row = await _ensure_domain(session, d)
        page_trackers = res.trackers.get(d)
        if page_trackers:
            row.trackers = sorted(set(row.trackers or []) | set(page_trackers))
        row.last_checked_at = now
        if d == final:
            row.redirect_chain = list(res.redirect_chain)
            row.http_status = res.http_status
            if screenshot_sha:
                row.screenshot_sha256 = screenshot_sha
        row.updated_at = now
        if res.responded and row.status == "blocked":
            # 7.5-112: заблокированный домен при проверке отвечает
            await set_domain_status(session, d, "blocked_but_active")
    await session.flush()
    return chain_domains


# --------------------------------------------------------------------------- накопление улик (post.captured.v1)


async def ingest_post(session: AsyncSession, post_id: int, *, resolve: bool = True) -> PostEvidence | None:
    """Улики поста → узлы и рёбра ``channel —evidence→ entity`` (7.5 п. 1–2), без расширения.

    Идемпотентно: рёбра уникальны по ``(src, dst, evidence, post_id)``, ссылки кэшируются в
    ``link_resolutions``. Телефоны — только ``hash_phone()`` (маска — в ``label`` узла).
    """
    post = await _get_post(session, post_id)
    if post is None or getattr(post, "is_stub", False):
        return None
    username = str(post.username).lower()
    channel_id = await _upsert_node(session, "channel", username)
    seen = post.published_at or post.first_seen_at

    found = evidence.extract_text_evidence(post.text_raw)
    ocr = await _ocr_text(list(post.media or []))
    if ocr:
        found.merge(evidence.extract_text_evidence(ocr))
    found.merge(evidence.split_links(list(post.links or [])))
    for name in post.mentions or []:
        name = str(name).lower().lstrip("@")
        if evidence.is_bot_name(name):
            found.bots.add(name)
        elif name:
            found.channels.add(name)
    found.channels.discard(username)

    for bot in sorted(found.bots):
        node = await _upsert_node(session, "bot", bot, f"@{bot}")
        await _upsert_edge(session, channel_id, node, "bot", post_id=post_id, seen_at=seen)
    for promo in sorted(found.promos):
        node = await _upsert_node(session, "promo", promo)
        await _upsert_edge(session, channel_id, node, "promo", post_id=post_id, seen_at=seen)
    for digest, phone in sorted(found.phones.items()):
        node = await _upsert_node(session, "phone_hash", digest, phone.mask)
        await _upsert_edge(session, channel_id, node, "phone", post_id=post_id, seen_at=seen)
    for tracker in sorted(found.trackers):
        node = await _upsert_node(session, "tracker", tracker)
        await _upsert_edge(session, channel_id, node, "tracker", post_id=post_id, seen_at=seen, detail={"from": "text"})
    for mention in sorted(found.channels):
        if not _USERNAME_RE.match(mention):
            continue
        node = await _upsert_node(session, "channel", mention)
        await _upsert_edge(session, channel_id, node, "mention", weight=0.0, post_id=post_id, seen_at=seen)

    touched: set[str] = set()
    for url in found.urls:
        href_domain = evidence.domain_of(url)
        res: Resolution | None = None
        screenshot_sha: str | None = None
        if resolve:
            res, screenshot_sha = await _resolve_cached(session, url)
        chain = await _apply_resolution(session, res, screenshot_sha) if res is not None else []
        final = res.final_domain if res is not None else None
        ordered: list[str] = []
        for d in [href_domain, *chain]:
            if d and d not in ordered:
                ordered.append(d)
        safe_url = mask_phones_in_text(url)
        evidence_domains: list[str] = []
        for d in ordered:
            if not evidence.is_evidence_domain(d):
                continue
            await _ensure_domain(session, d)
            if final is None and d == href_domain:
                kind = "href"
            elif d == final:
                kind = "final"
            elif d == href_domain:
                kind = "href"
            else:
                kind = "hop"
            node = await _upsert_node(session, "domain", d)
            await _upsert_edge(
                session,
                channel_id,
                node,
                "domain",
                post_id=post_id,
                seen_at=seen,
                detail={"kind": kind, "url": safe_url},
            )
            evidence_domains.append(d)
        touched.update(evidence_domains)
        for a, b in zip(evidence_domains, evidence_domains[1:], strict=False):
            na, nb = await _upsert_node(session, "domain", a), await _upsert_node(session, "domain", b)
            await _upsert_edge(session, na, nb, "redirect")
        if res is not None:
            for page_domain, trackers in sorted(res.trackers.items()):
                if not evidence.is_evidence_domain(page_domain):
                    continue
                dnode = await _upsert_node(session, "domain", page_domain)
                for tracker in trackers:
                    tnode = await _upsert_node(session, "tracker", tracker)
                    await _upsert_edge(session, dnode, tnode, "tracker")
                    await _upsert_edge(
                        session,
                        channel_id,
                        tnode,
                        "tracker",
                        post_id=post_id,
                        seen_at=seen,
                        detail={"from": "landing", "domain": page_domain},
                    )
    await session.flush()
    await refresh_mirrors(session, touched)
    return await get_post_evidence(session, post_id)


async def add_creative_edge(
    session: AsyncSession, post_id: int, group_id: int | str, similarity: float | None, kind: str | None = None
) -> bool:
    """``creative.grouped.v1``: ребро ``channel —creative→ creative_group`` (или ``—text→ text_print``).

    Креатив — при сходстве ≥ 0.88 (вес 0.3), текст — MinHash ≥ 0.8 (вес 0.35). Сходство в процентах (>1)
    приводится к 0..1. ``False`` — ребро не создано (мало сходство / нет поста).
    """
    post = await _get_post(session, post_id)
    if post is None:
        return False
    sim = float(similarity) if similarity is not None else 1.0
    if sim > 1.0:
        sim /= 100.0
    is_text = (kind or "").lower() in {"text", "text_print", "minhash"}
    if sim + 1e-9 < (TEXT_MIN_SIMILARITY if is_text else CREATIVE_MIN_SIMILARITY):
        return False
    channel_id = await _upsert_node(session, "channel", str(post.username).lower())
    node = await _upsert_node(session, "text_print" if is_text else "creative_group", str(group_id))
    await _upsert_edge(
        session,
        channel_id,
        node,
        "text" if is_text else "creative",
        post_id=post_id,
        seen_at=post.published_at or post.first_seen_at,
        detail={"similarity": round(sim, 4)},
    )
    await session.flush()
    return True


# --------------------------------------------------------------------------- загрузка графа


def _node_info(row: Node) -> NodeInfo:
    return NodeInfo(id=row.id, type=row.type, value=row.value, label=row.label)


def _edge_info(row: Edge) -> EdgeInfo:
    return EdgeInfo(
        id=row.id,
        src=row.src_node,
        dst=row.dst_node,
        evidence=row.evidence,
        weight=row.weight,
        post_id=row.post_id,
        seen_at=row.seen_at,
        detail=row.detail,
    )


async def _load_nodes(session: AsyncSession, ids: Iterable[int] | None = None) -> dict[int, NodeInfo]:
    stmt = select(Node)
    if ids is not None:
        id_list = list(ids)
        if not id_list:
            return {}
        stmt = stmt.where(Node.id.in_(id_list))
    return {r.id: _node_info(r) for r in (await session.execute(stmt)).scalars()}


async def _load_edges_among(session: AsyncSession, ids: Iterable[int] | None = None) -> list[EdgeInfo]:
    stmt = select(Edge).where(Edge.evidence.not_in(tuple(algo.NON_EVIDENCE)))
    if ids is not None:
        id_list = list(ids)
        if not id_list:
            return []
        stmt = stmt.where(Edge.src_node.in_(id_list), Edge.dst_node.in_(id_list))
    return [_edge_info(r) for r in (await session.execute(stmt.order_by(Edge.id))).scalars()]


async def _incident_edges(session: AsyncSession, frontier: set[int]) -> list[EdgeInfo]:
    if not frontier:
        return []
    ids = list(frontier)
    stmt = select(Edge).where(or_(Edge.src_node.in_(ids), Edge.dst_node.in_(ids))).order_by(Edge.id)
    return [_edge_info(r) for r in (await session.execute(stmt)).scalars()]


async def _domain_trackers(session: AsyncSession, domains: Iterable[str]) -> dict[str, list[str]]:
    names = list(set(domains))
    if not names:
        return {}
    rows = (await session.execute(select(Domain.domain, Domain.trackers).where(Domain.domain.in_(names)))).all()
    return {d: list(t or []) for d, t in rows}


async def _post_media(session: AsyncSession, post_ids: Iterable[int]) -> dict[int, list[str]]:
    ids = sorted(set(post_ids))
    collector = _neighbor("collector")
    if not ids or collector is None:
        return {}
    posts = await collector.get_posts(session, ids)
    return {p.id: list(p.media or []) for p in posts}


# --------------------------------------------------------------------------- кластеризация


async def _analyze(session: AsyncSession, members: set[int], nodes: Mapping[int, NodeInfo], edges: list[EdgeInfo]):
    domains = [nodes[n].value for n in members if nodes[n].type == "domain"]
    trackers = await _domain_trackers(session, domains)
    post_ids = {e.post_id for e in edges if e.post_id and e.src in members}
    media = await _post_media(session, post_ids)
    return algo.analyze_cluster(members, nodes, edges, domain_trackers=trackers, post_media=media)


async def _match_cluster(session: AsyncSession, publishers: list[int], claimed: set[int]) -> int | None:
    """Существующий кластер с наибольшим пересечением издателей (стабильный id при пересчёте)."""
    if not publishers:
        return None
    rows = (
        await session.execute(
            select(ClusterMember.cluster_id, func.count())
            .where(ClusterMember.node_id.in_(publishers), ClusterMember.role == "publisher")
            .group_by(ClusterMember.cluster_id)
        )
    ).all()
    best = sorted(((-int(cnt), int(cid)) for cid, cnt in rows if int(cid) not in claimed))
    return best[0][1] if best else None


async def _owned_destinations(session: AsyncSession, node_ids: Iterable[int]) -> set[int]:
    ids = list(node_ids)
    if not ids:
        return set()
    rows = await session.execute(select(Edge.src_node).where(Edge.evidence == "owner", Edge.src_node.in_(ids)))
    return {int(r[0]) for r in rows}


def _load_template(addressee: str) -> string.Template:
    path = REQUEST_TEMPLATES_DIR / f"{addressee}.md"
    return string.Template(path.read_text(encoding="utf-8"))


async def _draft_requests(
    session: AsyncSession, cluster: Cluster, analysis: ClusterAnalysis, nodes: Mapping[int, NodeInfo]
) -> None:
    """Черновики официальных запросов (7.5 п. 10) для destination без установленного владельца."""
    destinations = sorted(n for n, roles in analysis.roles.items() if "destination" in roles)
    owned = await _owned_destinations(session, destinations)
    blockable = await _blockable(session, destinations)
    channels = ", ".join(f"@{nodes[n].value}" for n in analysis.publishers)
    evidence_lines = _evidence_lines(analysis, nodes)
    for node_id in destinations:
        if node_id in owned or node_id not in blockable:
            continue
        info = nodes[node_id]
        if info.type == "bot":
            targets = [("telegram", f"@{info.value}", "bot")]
        elif info.type == "domain":
            targets = [("registrar", info.value, "domain"), ("hosting", info.value, "domain")]
        else:
            continue
        domain_row = await _get_domain_row(session, info.value) if info.type == "domain" else None
        for addressee, target, target_type in targets:
            text = _render_request(
                addressee,
                {
                    "number": f"KZ-{cluster.id}-{addressee[:3].upper()}-{node_id}",
                    "date": utcnow().date().isoformat(),
                    "addressee_title": ADDRESSEE_TITLES[addressee],
                    "target": target,
                    "cluster_id": str(cluster.id),
                    "confidence": f"{round(analysis.confidence * 100)}%",
                    "channels": channels or "—",
                    "evidence": evidence_lines or "—",
                    "redirect_chain": " → ".join(domain_row.redirect_chain)
                    if domain_row and domain_row.redirect_chain
                    else "—",
                    "screenshot": domain_row.screenshot_sha256 if domain_row and domain_row.screenshot_sha256 else "—",
                    "domain_status": _domain_status_text(domain_row),
                    "mirror_of": domain_row.mirror_of if domain_row and domain_row.mirror_of else "",
                },
            )
            stmt = pg_insert(Request).values(
                cluster_id=cluster.id,
                addressee=addressee,
                target_type=target_type,
                target=target,
                draft_text=text,
                status="draft",
            )
            stmt = stmt.on_conflict_do_update(
                constraint="uq_requests_cluster_id_addressee_target",
                set_={"draft_text": stmt.excluded.draft_text, "updated_at": func.now()},
                where=(Request.status == "draft") & (Request.draft_text != stmt.excluded.draft_text),
            )
            await session.execute(stmt)


def _domain_status_text(row: Domain | None) -> str:
    """Статус домена по-русски; «(зеркало заблокированного: …)» — только если известен первоисточник."""
    if row is None:
        return "нет данных"
    title = DOMAIN_STATUS_TITLES.get(row.status, row.status)
    if not row.mirror_of:
        return title
    if row.status == "mirror":
        return f"зеркало заблокированного домена {row.mirror_of}"
    return f"{title} (зеркало заблокированного домена {row.mirror_of})"


def _render_request(addressee: str, fields: Mapping[str, str]) -> str:
    return mask_phones_in_text(_load_template(addressee).safe_substitute(fields))


def _evidence_lines(analysis: ClusterAnalysis, nodes: Mapping[int, NodeInfo]) -> str:
    return _evidence_text(nodes[node_id] for node_id in sorted(analysis.member_ids))


def _evidence_text(infos: Iterable[NodeInfo | NodeOut]) -> str:
    by_type: dict[str, list[str]] = defaultdict(list)
    for info in infos:
        if info.type == "phone_hash":
            by_type["phone_hash"].append(_phone_label(info.label) or "телефон (хеш)")
        elif info.type in {"tracker", "promo", "bot", "domain"}:
            by_type[info.type].append(f"@{info.value}" if info.type == "bot" else info.value)
    titles = {
        "domain": "Домены",
        "tracker": "Счётчики аналитики",
        "promo": "Промокоды",
        "bot": "Боты",
        "phone_hash": "Телефоны (маска)",
    }
    return "\n".join(f"- {titles[t]}: {', '.join(v)}" for t, v in by_type.items() if v)


async def _persist(
    session: AsyncSession,
    members: set[int],
    nodes: Mapping[int, NodeInfo],
    edges: list[EdgeInfo],
    *,
    red_post_ids: set[int],
    claimed: set[int],
) -> int | None:
    analysis = await _analyze(session, members, nodes, edges)
    if len(analysis.publishers) < 2:
        return None
    cluster_id = await _match_cluster(session, analysis.publishers, claimed)
    cluster = await session.get(Cluster, cluster_id) if cluster_id is not None else None
    created = cluster is None
    if cluster is None:
        cluster = Cluster(algo_version=ALGO_VERSION, confidence=0.0)
        session.add(cluster)
        await session.flush()
    claimed.add(cluster.id)

    fingerprint = analysis.fingerprint()
    changed = created or cluster.fingerprint != fingerprint
    post_ids = sorted({e.post_id for e in edges if e.post_id and e.src in analysis.publishers and e.dst in members})

    if changed:
        cluster.confidence = round(analysis.confidence, 6)
        cluster.roles = {nodes[n].key: sorted(r) for n, r in sorted(analysis.roles.items())}
        cluster.hypotheses = {k: round(v, 6) for k, v in analysis.hypotheses.items()}
        cluster.algo_version = ALGO_VERSION
        cluster.origin_node_id = analysis.origin_node_id
        cluster.details = {
            "pairs": [
                {
                    "a": nodes[p.a].value,
                    "b": nodes[p.b].value,
                    "confidence": round(p.confidence, 6),
                    "groups": p.groups,
                    "shared": [nodes[n].key for n in p.shared],
                }
                for p in analysis.pairs[:500]
            ],
            "features": analysis.features,
            "pagerank": {
                str(n): round(v, 8) for n, v in analysis.pagerank.items() if nodes[n].type in {"domain", "bot"}
            },
            "post_ids": post_ids[:2000],
        }
        cluster.fingerprint = fingerprint
        cluster.updated_at = utcnow()
        await session.execute(delete(ClusterMember).where(ClusterMember.cluster_id == cluster.id))
        rows = [
            {"cluster_id": cluster.id, "node_id": n, "role": role}
            for n, roles in sorted(analysis.roles.items())
            for role in sorted(roles)
        ]
        if rows:
            await session.execute(pg_insert(ClusterMember).values(rows).on_conflict_do_nothing())
        # каналы ушли в этот кластер — убрать их из других; кластер без 2 издателей удаляется
        await _detach_from_other_clusters(session, cluster.id, analysis.publishers)
    # черновики обновляются и без изменения состава: статус домена-цели мог смениться (зеркало → запрошена блокировка)
    await _draft_requests(session, cluster, analysis, nodes)

    was_red = cluster.has_red
    has_red = was_red or bool(red_post_ids & set(post_ids))
    if not has_red:
        for pid in post_ids[:200]:
            if await _post_is_red(session, pid):
                has_red = True
                break
    cluster.has_red = has_red
    await session.flush()

    if changed:
        await publish(
            session, CLUSTER_UPDATED, f"cluster/{cluster.id}", {"cluster_id": cluster.id, "post_ids": post_ids}
        )
    if has_red and (changed or not was_red):
        await publish(session, NETWORK_FOUND, f"cluster/{cluster.id}", {"cluster_id": cluster.id, "post_ids": post_ids})
    return cluster.id


async def _detach_from_other_clusters(session: AsyncSession, cluster_id: int, publishers: list[int]) -> None:
    if not publishers:
        return
    others = (
        await session.execute(
            select(ClusterMember.cluster_id)
            .where(
                ClusterMember.node_id.in_(publishers),
                ClusterMember.role == "publisher",
                ClusterMember.cluster_id != cluster_id,
            )
            .distinct()
        )
    ).scalars()
    for other in list(others):
        await session.execute(
            delete(ClusterMember).where(ClusterMember.cluster_id == other, ClusterMember.node_id.in_(publishers))
        )
        left = (
            await session.execute(
                select(func.count()).where(ClusterMember.cluster_id == other, ClusterMember.role == "publisher")
            )
        ).scalar_one()
        if int(left) < 2:
            await session.execute(delete(Cluster).where(Cluster.id == other))
        else:
            await session.execute(update(Cluster).where(Cluster.id == other).values(fingerprint=None))


async def _discover_sources(session: AsyncSession, channel_nodes: Iterable[int]) -> list[str]:
    """Каналы из упоминаний, которых нет в collector → ``source.discovered.v1`` (7.5 п. 3)."""
    ids = list(channel_nodes)
    if not ids:
        return []
    rows = (
        await session.execute(
            select(Node.value, func.min(Edge.post_id))
            .join(Edge, Edge.dst_node == Node.id)
            .where(Edge.evidence == "mention", Edge.src_node.in_(ids), Node.type == "channel")
            .group_by(Node.value)
            .order_by(Node.value)
        )
    ).all()
    published: list[str] = []
    for username, post_id in rows:
        if not _USERNAME_RE.match(username) or evidence.is_bot_name(username):
            continue
        if await _channel_known(session, username):
            continue
        subject = f"channel/{username}"
        already = (
            await session.execute(
                select(OutboxEvent.id)
                .where(OutboxEvent.type == SOURCE_DISCOVERED, OutboxEvent.subject == subject)
                .limit(1)
            )
        ).first()
        if already:
            continue
        await publish(
            session,
            SOURCE_DISCOVERED,
            subject,
            {"username": username, "reason": "mention", "post_id": int(post_id) if post_id else None},
            source="kuzatuv/graph",
        )
        published.append(username)
    return published


async def expand_and_cluster(session: AsyncSession, post_id: int, *, red_post_ids: Iterable[int] = ()) -> int | None:
    """Затравка (7.5 п. 1–11): BFS от узлов поста → union-find + Louvain → кластер с каналом поста.

    Возвращает id кластера, в который попал канал поста (``None`` — сети нет: меньше 2 каналов).
    """
    seed_edges = (await session.execute(select(Edge).where(Edge.post_id == post_id))).scalars().all()
    seeds = {e.src_node for e in seed_edges} | {e.dst_node for e in seed_edges if e.evidence not in algo.NON_EVIDENCE}
    channel_node: int | None = None
    post = await _get_post(session, post_id)
    if post is not None:
        found = (
            await session.execute(
                select(Node.id).where(Node.type == "channel", Node.value == str(post.username).lower())
            )
        ).scalar_one_or_none()
        if found is not None:
            channel_node = int(found)
            seeds.add(channel_node)
    if not seeds:
        return None

    async def neighbors(frontier: set[int]) -> list[EdgeInfo]:
        return await _incident_edges(session, frontier)

    bfs = await algo.bfs_expand(sorted(seeds), neighbors)
    nodes = await _load_nodes(session, bfs.nodes)
    edges = await _load_edges_among(session, bfs.nodes)
    communities = algo.detect_communities(bfs.nodes, edges)
    target = channel_node if channel_node is not None else min(seeds)
    community = next((c for c in communities if target in c), None)
    await _discover_sources(session, [n for n in bfs.nodes if nodes.get(n) and nodes[n].type == "channel"])
    if community is None:
        return None
    return await _persist(session, community, nodes, edges, red_post_ids=set(red_post_ids), claimed=set())


async def rebuild_clusters(session: AsyncSession) -> list[int]:
    """Пересчитать все кластеры по всему графу (union-find + Louvain), например после импорта или для демо."""
    nodes = await _load_nodes(session)
    edges = await _load_edges_among(session)
    communities = algo.detect_communities(nodes.keys(), edges)
    claimed: set[int] = set()
    ids: list[int] = []
    for community in communities:
        if sum(1 for n in community if nodes[n].type == "channel") < 2:
            continue  # одиночный канал со своими уликами — не сеть
        inner = [e for e in edges if e.src in community and e.dst in community]
        cid = await _persist(session, community, nodes, inner, red_post_ids=set(), claimed=claimed)
        if cid is not None:
            ids.append(cid)
    await _discover_sources(session, [n for n, info in nodes.items() if info.type == "channel"])
    return ids


async def cluster_ids_for_post(session: AsyncSession, post_id: int) -> list[int]:
    channel_ids = select(Edge.src_node).where(Edge.post_id == post_id)
    rows = await session.execute(
        select(ClusterMember.cluster_id)
        .where(ClusterMember.node_id.in_(channel_ids), ClusterMember.role == "publisher")
        .distinct()
    )
    return sorted(int(r[0]) for r in rows)


# --------------------------------------------------------------------------- чтение: улики, домены


async def get_post_evidence(session: AsyncSession, post_id: int) -> PostEvidence:
    """Улики поста из графа: ``{domains, bots, promos, phone_hashes, trackers}`` (+ маски, упоминания)."""
    rows = (
        await session.execute(
            select(Edge, Node).join(Node, Node.id == Edge.dst_node).where(Edge.post_id == post_id).order_by(Edge.id)
        )
    ).all()
    out = PostEvidence(post_id=post_id)
    src_ids = {edge.src_node for edge, _ in rows}
    if src_ids:
        channel = (
            await session.execute(select(Node.value).where(Node.id.in_(src_ids), Node.type == "channel"))
        ).first()
        out.channel = channel[0] if channel else None

    def add(lst: list[str], value: str) -> None:
        if value not in lst:
            lst.append(value)

    for edge, node in rows:
        if node.type == "domain":
            add(out.domains, node.value)
            if (edge.detail or {}).get("kind") == "final":
                add(out.final_domains, node.value)
        elif node.type == "bot":
            add(out.bots, node.value)
        elif node.type == "promo":
            add(out.promos, node.value)
        elif node.type == "phone_hash":
            add(out.phone_hashes, node.value)
            label = _phone_label(node.label)
            if label:
                add(out.phone_masks, label)
        elif node.type == "tracker":
            add(out.trackers, node.value)
        elif node.type == "channel" and edge.evidence == "mention":
            add(out.mentions, node.value)
        elif node.type == "creative_group":
            add(out.creative_groups, node.value)
        elif node.type == "text_print":
            add(out.text_prints, node.value)
    # домены без редиректа (или не разрешённые) — сами конечные
    if out.domains and not out.final_domains:
        out.final_domains = list(out.domains)
    return out


def _domain_out(row: Domain) -> DomainOut:
    return DomainOut.model_validate(row)


async def get_domain(session: AsyncSession, domain: str) -> DomainOut | None:
    name = evidence.normalize_domain(domain)
    if not name:
        return None
    row = await _get_domain_row(session, name)
    return _domain_out(row) if row else None


async def domain_status(session: AsyncSession, domain: str) -> str | None:
    """Статус домена (``new``/``mirror``/``requested``/``blocked``/``blocked_but_active``) или ``None``."""
    row = await get_domain(session, domain)
    return row.status if row else None


async def is_blocked_or_mirror(session: AsyncSession, domain: str) -> bool:
    """Домен в списке заблокированных (в т.ч. ``blocked_but_active``) или помечен зеркалом (признак 7.4)."""
    row = await get_domain(session, domain)
    if row is None:
        return False
    return row.status in (*BLOCKED_STATUSES, "mirror") or row.mirror_of is not None


async def list_domains(session: AsyncSession, status: str | Sequence[str] | None = None) -> list[DomainOut]:
    stmt = select(Domain).order_by(Domain.domain)
    if status:
        statuses = [status] if isinstance(status, str) else list(status)
        bad = [s for s in statuses if s not in DOMAIN_STATUSES]
        if bad:
            raise ValueError(f"Недопустимый статус домена: {', '.join(bad)}")
        stmt = stmt.where(Domain.status.in_(statuses))
    return [_domain_out(r) for r in (await session.execute(stmt)).scalars()]


async def channels_count_for_entity(session: AsyncSession, type_: str, value: str) -> int:
    """В скольких разных каналах встречается сущность (для признака ``shared_promo_or_bot``: 3+ каналов).

    ``type_``: ``promo``/``bot``/``domain``/``tracker``/``phone_hash`` (или ``phone`` — сырой номер, будет
    захеширован; ``creative_group``/``text_print``).
    """
    t = type_.lower()
    v = value.strip()
    if t == "phone":
        try:
            t, v = "phone_hash", hash_phone(v)
        except ValueError:
            return 0
    elif t == "bot":
        v = v.lstrip("@").lower()
    elif t == "domain":
        v = evidence.normalize_domain(v) or v
    if t not in NODE_TYPES:
        raise ValueError(f"Недопустимый тип сущности: {type_}")
    node_id = (await session.execute(select(Node.id).where(Node.type == t, Node.value == v))).scalar_one_or_none()
    if node_id is None:
        return 0
    channel_nodes = select(Node.id).where(Node.type == "channel")
    count = (
        await session.execute(
            select(func.count(func.distinct(Edge.src_node))).where(
                Edge.dst_node == node_id,
                Edge.src_node.in_(channel_nodes),
                Edge.evidence.not_in(tuple(algo.NON_EVIDENCE)),
                Edge.post_id.is_not(None),
            )
        )
    ).scalar_one()
    return int(count)


# --------------------------------------------------------------------------- чтение: кластеры


def _top_hypothesis(hypotheses: Mapping[str, float]) -> str | None:
    if not hypotheses:
        return None
    return max(sorted(hypotheses), key=lambda k: hypotheses[k])


async def _summary(session: AsyncSession, cluster: Cluster) -> ClusterSummary:
    rows = (
        await session.execute(
            select(Node, ClusterMember.role)
            .join(ClusterMember, ClusterMember.node_id == Node.id)
            .where(ClusterMember.cluster_id == cluster.id)
        )
    ).all()
    channels = sorted({n.value for n, role in rows if role == "publisher"})
    destinations = sorted({f"@{n.value}" if n.type == "bot" else n.value for n, role in rows if role == "destination"})
    origin = None
    if cluster.origin_node_id is not None:
        node = await session.get(Node, cluster.origin_node_id)
        if node is not None:
            origin = f"@{node.value}" if node.type == "bot" else node.value
    return ClusterSummary(
        id=cluster.id,
        confidence=cluster.confidence,
        algo_version=cluster.algo_version,
        updated_at=cluster.updated_at,
        hypotheses=dict(cluster.hypotheses or {}),
        top_hypothesis=_top_hypothesis(cluster.hypotheses or {}),
        channels=channels,
        destinations=destinations,
        origin=origin,
        has_red=cluster.has_red,
        members_count=len({n.id for n, _ in rows}),
    )


async def list_clusters(session: AsyncSession, min_confidence: float | None = None) -> list[ClusterSummary]:
    """Кластеры (сети) с уверенностью ≥ ``min_confidence`` (0..1), по убыванию уверенности."""
    stmt = select(Cluster).order_by(Cluster.confidence.desc(), Cluster.id)
    if min_confidence is not None:
        if min_confidence > 1:
            min_confidence = min_confidence / 100.0  # TODO(вопрос): фронт может прислать проценты
        stmt = stmt.where(Cluster.confidence >= min_confidence - 1e-9)
    clusters = (await session.execute(stmt)).scalars().all()
    return [await _summary(session, c) for c in clusters]


async def get_cluster(session: AsyncSession, cluster_id: int) -> ClusterDetail | None:
    """Профиль сети: узлы с ролями, общие улики, пары каналов, гипотезы, домены, черновики запросов."""
    cluster = await session.get(Cluster, cluster_id)
    if cluster is None:
        return None
    summary = await _summary(session, cluster)
    member_rows = (
        await session.execute(
            select(Node, ClusterMember.role)
            .join(ClusterMember, ClusterMember.node_id == Node.id)
            .where(ClusterMember.cluster_id == cluster.id)
            .order_by(Node.type, Node.value)
        )
    ).all()
    pagerank = {int(k): v for k, v in (cluster.details or {}).get("pagerank", {}).items()}
    by_id: dict[int, NodeOut] = {}
    for node, role in member_rows:
        out = by_id.get(node.id)
        if out is None:
            label = _phone_label(node.label) if node.type == "phone_hash" else node.label
            out = NodeOut(id=node.id, type=node.type, value=node.value, label=label, pagerank=pagerank.get(node.id))
            by_id[node.id] = out
        if role not in out.roles:
            out.roles.append(role)
    member_ids = list(by_id)
    edges = await _load_edges_among(session, member_ids)
    channel_ids = {n.id for n in by_id.values() if n.type == "channel"}
    shared: list[dict[str, Any]] = []
    for node in by_id.values():
        if node.type == "channel":
            continue
        chans = sorted({by_id[e.src].value for e in edges if e.dst == node.id and e.src in channel_ids})
        if len(chans) >= 2:
            shared.append(
                {
                    "type": node.type,
                    "value": node.label if node.type == "phone_hash" else node.value,
                    "channels": chans,
                    "count": len(chans),
                }
            )
    shared.sort(key=lambda x: (-x["count"], x["type"], str(x["value"])))
    domain_names = [n.value for n in by_id.values() if n.type == "domain"]
    domains = [
        _domain_out(r)
        for r in (
            await session.execute(select(Domain).where(Domain.domain.in_(domain_names)).order_by(Domain.domain))
        ).scalars()
    ]
    requests = await list_requests(session, cluster_id=cluster.id)
    details = cluster.details or {}
    pairs = [
        PairOut(
            a=p["a"],
            b=p["b"],
            confidence=p["confidence"],
            groups=p.get("groups", {}),
            shared=[_mask_key(k, by_id) for k in p.get("shared", [])],
        )
        for p in details.get("pairs", [])
    ]
    return ClusterDetail(
        **summary.model_dump(),
        roles={
            k if not k.startswith("phone_hash:") else _mask_key(k, by_id): v for k, v in (cluster.roles or {}).items()
        },
        origin_node=by_id.get(cluster.origin_node_id) if cluster.origin_node_id else None,
        nodes=sorted(by_id.values(), key=lambda n: (n.type, n.value)),
        edges=[
            EdgeOut(
                id=e.id,
                src_node=e.src,
                dst_node=e.dst,
                evidence=e.evidence,
                weight=e.weight,
                post_id=e.post_id,
                seen_at=e.seen_at,
            )
            for e in edges[:2000]
        ],
        pairs=pairs,
        post_ids=list(details.get("post_ids", [])),
        domains=domains,
        requests=requests,
        features=dict(details.get("features", {})),
        shared_evidence=shared,
    )


def _mask_key(key: str, by_id: Mapping[int, NodeOut]) -> str:
    """``phone_hash:<hmac>`` → ``phone_hash:+998 90 ***-**-12`` (маска для экрана)."""
    if not key.startswith("phone_hash:"):
        return key
    value = key.split(":", 1)[1]
    for node in by_id.values():
        if node.type == "phone_hash" and node.value == value:
            return f"phone_hash:{node.label or PHONE_HIDDEN_LABEL}"
    return f"phone_hash:{PHONE_HIDDEN_LABEL}"


async def get_cluster_for_post(session: AsyncSession, post_id: int) -> ClusterDetail | None:
    """Кластер, в котором канал поста — издатель (если несколько — с наибольшей уверенностью)."""
    ids = await cluster_ids_for_post(session, post_id)
    if not ids:
        return None
    best = (
        await session.execute(
            select(Cluster.id).where(Cluster.id.in_(ids)).order_by(Cluster.confidence.desc(), Cluster.id).limit(1)
        )
    ).scalar_one()
    return await get_cluster(session, int(best))


async def get_cluster_domains(session: AsyncSession, cluster_id: int) -> list[DomainOut]:
    """Домены кластера (для карточки дела: зеркала, скриншоты лендингов)."""
    rows = (
        await session.execute(
            select(Domain)
            .join(Node, (Node.type == "domain") & (Node.value == Domain.domain))
            .join(ClusterMember, ClusterMember.node_id == Node.id)
            .where(ClusterMember.cluster_id == cluster_id)
            .distinct()
            .order_by(Domain.domain)
        )
    ).scalars()
    return [_domain_out(r) for r in rows]


# --------------------------------------------------------------------------- запросы


def _request_out(row: Request) -> RequestOut:
    return RequestOut.model_validate(row)


async def list_requests(
    session: AsyncSession, cluster_id: int | None = None, status: str | None = None
) -> list[RequestOut]:
    stmt = select(Request).order_by(Request.id)
    if cluster_id is not None:
        stmt = stmt.where(Request.cluster_id == cluster_id)
    if status is not None:
        stmt = stmt.where(Request.status == status)
    return [_request_out(r) for r in (await session.execute(stmt)).scalars()]


async def send_request(session: AsyncSession, request_id: int, by_user: str) -> RequestOut | None:
    """Инспектор отправил запрос: ``status='sent'``; домен-цель (новый/зеркало) → ``status='requested'``."""
    row = await session.get(Request, request_id)
    if row is None:
        return None
    if row.status != "draft":
        raise ValueError("Запрос уже отправлен или закрыт")
    row.status = "sent"
    row.sent_by = by_user
    row.sent_at = utcnow()
    row.updated_at = utcnow()
    if row.target_type == "domain":
        domain = await _get_domain_row(session, row.target)
        if domain is not None and domain.status in ("new", "mirror"):
            await set_domain_status(session, row.target, "requested")
    await session.flush()
    return _request_out(row)


async def draft_payment_request(session: AsyncSession, cluster_id: int, target: str) -> RequestOut | None:
    """Черновик запроса в платёжную систему (шаблон ``payment.md``) — создаёт инспектор вручную.

    Реквизиты платежей система не собирает, поэтому ``target`` — ресурс, принимающий платежи (домен или бот),
    который указал инспектор. Повторный вызов обновляет ещё не отправленный черновик. ``None`` — нет кластера.
    """
    detail = await get_cluster(session, cluster_id)
    if detail is None:
        return None
    target = target.strip()
    if target.startswith("@"):
        target_type, target = "bot", "@" + target.lstrip("@").lower()
    else:
        host = urlsplit(target).hostname if "://" in target else target.split("/")[0]
        target_type, target = "domain", evidence.normalize_domain(host) or ""
    if not target or target == "@":
        raise ValueError("Укажите домен или бота, принимающего платежи")
    text = _render_request(
        "payment",
        {
            "number": f"KZ-{cluster_id}-PAY-{utcnow().strftime('%Y%m%d')}",
            "date": utcnow().date().isoformat(),
            "addressee_title": ADDRESSEE_TITLES["payment"],
            "target": target,
            "cluster_id": str(cluster_id),
            "confidence": f"{round(detail.confidence * 100)}%",
            "channels": ", ".join(f"@{c}" for c in detail.channels) or "—",
            "evidence": _evidence_text(detail.nodes) or "—",
        },
    )
    stmt = pg_insert(Request).values(
        cluster_id=cluster_id,
        addressee="payment",
        target_type=target_type,
        target=target,
        draft_text=text,
        status="draft",
    )
    stmt = stmt.on_conflict_do_update(
        constraint="uq_requests_cluster_id_addressee_target",
        set_={"draft_text": stmt.excluded.draft_text, "updated_at": func.now()},
        where=Request.status == "draft",
    )
    await session.execute(stmt)
    await session.flush()
    row = (
        await session.execute(
            select(Request).where(
                Request.cluster_id == cluster_id, Request.addressee == "payment", Request.target == target
            )
        )
    ).scalar_one()
    await session.refresh(row)
    return _request_out(row)


async def set_destination_owner(session: AsyncSession, type_: str, value: str, legal_entity: str) -> None:
    """Установленный владелец назначения (юрлицо) — для такого destination запросы не формируются."""
    if type_ not in {"domain", "bot"}:
        raise ValueError("Владелец задаётся только для домена или бота")
    v = evidence.normalize_domain(value) if type_ == "domain" else value.lstrip("@").lower()
    if not v or not legal_entity.strip():
        raise ValueError("Пустое значение")
    dst = await _upsert_node(session, type_, v)
    owner = await _upsert_node(session, "legal_entity", legal_entity.strip())
    await _upsert_edge(session, dst, owner, "owner", weight=0.0)
    await session.flush()


# --------------------------------------------------------------------------- импорт / экспорт блок-листа


def _parse_date(value: Any) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value).strip()[:10])
    except ValueError:
        return None


async def import_blocked_domains(session: AsyncSession, rows: Iterable[Any]) -> ImportReport:
    """Импорт заблокированных доменов → ``status='blocked'`` (+ поиск зеркал).

    Строка — ``str`` (домен или URL) или словарь ``{domain|url, reason?, blocked_at?, source?}``.
    Отчёт: сколько принято, создано, обновлено, без изменений и какие строки отклонены и почему.
    """
    report = ImportReport()
    seen: set[str] = set()
    for index, raw in enumerate(rows, start=1):
        report.total += 1
        if isinstance(raw, Mapping):
            value = raw.get("domain") or raw.get("url") or raw.get("site") or ""
            reason = raw.get("reason")
            source = raw.get("source") or "committee"
            blocked_at = _parse_date(raw.get("blocked_at"))
        else:
            value, reason, source, blocked_at = raw, None, "committee", None
        text = str(value or "").strip()
        if not text:
            report.rejected.append(RejectedRow(row=index, value=None, reason="Пустой домен"))
            continue
        name = evidence.domain_of(text if "://" in text else f"http://{text}")
        if not name or not _DOMAIN_RE.match(name):
            report.rejected.append(RejectedRow(row=index, value=text[:200], reason="Некорректный домен"))
            continue
        if name in seen:
            report.rejected.append(RejectedRow(row=index, value=name, reason="Повтор домена в файле"))
            continue
        seen.add(name)
        report.accepted += 1
        existing = await _get_domain_row(session, name)
        if existing is not None and existing.status in BLOCKED_STATUSES:
            report.unchanged += 1
            continue
        await set_domain_status(
            session,
            name,
            "blocked",
            reason=str(reason)[:1000] if reason else None,
            source=str(source)[:100],
            blocked_at=blocked_at,
        )
        if existing is None:
            report.created += 1
        else:
            report.updated += 1
    report.mirrors_found = await refresh_mirrors(session)
    return report


EXPORT_COLUMNS = (
    "domain",
    "status",
    "mirror_of",
    "trackers",
    "redirect_chain",
    "last_checked_at",
    "screenshot_sha256",
    "reason",
    "source",
    "blocked_at",
)


def _export_row(d: DomainOut) -> list[str]:
    return [
        d.domain,
        d.status,
        d.mirror_of or "",
        " ".join(d.trackers),
        " → ".join(d.redirect_chain),
        d.last_checked_at.isoformat() if d.last_checked_at else "",
        d.screenshot_sha256 or "",
        d.reason or "",
        d.source or "",
        d.blocked_at.isoformat() if d.blocked_at else "",
    ]


async def export_blocklist(
    session: AsyncSession, fmt: str = "csv", status: str | Sequence[str] | None = None
) -> tuple[bytes, str, str]:
    """Выгрузка для запроса на блокировку: ``(байты, content-type, имя файла)``; форматы ``csv``/``xlsx``.

    По умолчанию — заблокированные, работающие заблокированные, зеркала и домены с отправленным запросом.
    """
    domains = await list_domains(session, status or EXPORT_STATUSES)
    stamp = utcnow().strftime("%Y%m%d")
    if fmt == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(EXPORT_COLUMNS)
        for d in domains:
            writer.writerow(_export_row(d))
        return buf.getvalue().encode("utf-8-sig"), "text/csv; charset=utf-8", f"kuzatuv_blocklist_{stamp}.csv"
    if fmt == "xlsx":
        from openpyxl import Workbook

        wb = Workbook()
        ws = wb.active
        ws.title = "blocklist"
        ws.append(list(EXPORT_COLUMNS))
        for d in domains:
            ws.append(_export_row(d))
        out = io.BytesIO()
        wb.save(out)
        return (
            out.getvalue(),
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            f"kuzatuv_blocklist_{stamp}.xlsx",
        )
    raise ValueError("Формат выгрузки: csv или xlsx")


__all__ = [
    "ClusterDetail",
    "ClusterSummary",
    "DomainOut",
    "EdgeOut",
    "ImportReport",
    "NodeOut",
    "PairOut",
    "PostEvidence",
    "RequestOut",
    "add_creative_edge",
    "channels_count_for_entity",
    "cluster_ids_for_post",
    "domain_status",
    "expand_and_cluster",
    "export_blocklist",
    "get_cluster",
    "get_cluster_domains",
    "get_cluster_for_post",
    "get_domain",
    "get_post_evidence",
    "import_blocked_domains",
    "ingest_post",
    "is_blocked_or_mirror",
    "list_clusters",
    "list_domains",
    "list_requests",
    "rebuild_clusters",
    "refresh_mirrors",
    "send_request",
    "set_destination_owner",
    "set_domain_status",
    "draft_payment_request",
]
