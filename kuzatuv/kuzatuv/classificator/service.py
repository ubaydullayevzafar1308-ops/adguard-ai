"""Публичные функции модуля classificator — единственный вход для соседей (раздел 7.4 ТЗ, CONVENTIONS §3).

Транзакцией владеет вызывающий: функции делают максимум ``flush()``.

* :func:`recompute` — посчитать сигнал поста по **активному** набору правил knowledge. Сигналы неизменяемы:
  новый расчёт создаёт новую строку ``signals`` с ``recomputed_from`` = id предыдущей; у старых сигналов
  остаётся своя ``rule_set_version``. Если результат совпал с последним сигналом (та же версия набора, балл,
  статус, признаки) — новая строка не создаётся (идемпотентность повторной доставки событий).
* Статус ``red`` → событие ``ad.flagged.v1`` (только если балл или статус изменились — защита от цикла
  ``ad.flagged → graph → cluster.updated → пересчёт → ad.flagged``). Статус ``yellow`` → вызов
  ``cases.service.upsert_from_signal(session, signal)`` (если cases его предоставляет); кроме того
  :func:`list_signals` отдаёт жёлтые/красные сигналы для очереди.
* Данные соседей — только через их ``service``: collector (пост), knowledge (набор правил), inference (OCR),
  graph (домены, число каналов у промокода/бота, улики), smart_search (сходство с подтверждённым креативом).
  Отсутствующий модуль или функция соседа = нет данных для признака (сигнал считается без него).
"""

from __future__ import annotations

import asyncio
import importlib
import inspect
import json
import logging
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any

from pydantic_core import to_jsonable_python
from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from kuzatuv.core.blob import get_blob_store
from kuzatuv.core.db import utcnow
from kuzatuv.core.events import AD_FLAGGED, publish

from .models import LABELS, SIGNAL_STATUSES, Label, OcrCache, Signal
from .schemas import FeatureOut as FeatureOut
from .schemas import LabelOut as LabelOut
from .schemas import SignalOut as SignalOut
from .scoring import (
    TELEGRAM_HOSTS,
    CompiledRuleSet,
    DomainCheck,
    EntityCount,
    OcrImage,
    OcrWordIn,
    ScoringInput,
    ScoringResult,
    build_segments,
    extract,
    normalize_domain,
    parent_domains,
    score_post,
)

log = logging.getLogger(__name__)

#: синонимы решений по делу → метка
LABEL_ALIASES = {"violation": "violation", "ok": "ok", "confirmed": "violation", "dismissed": "ok"}
#: картинок поста на OCR, доменов на проверку в graph, сущностей на подсчёт каналов
MAX_IMAGES = 10
MAX_DOMAINS = 40
MAX_ENTITIES = 20

_LOCK_NS = 0x4B5A << 48  # «KZ»: пространство advisory-блокировок пересчёта сигнала поста

# =========================================================================== соседи


def neighbor(module: str, func_name: str) -> Callable[..., Any] | None:
    """Функция ``kuzatuv.<module>.service.<func_name>`` или None, если модуля/функции нет."""
    name = f"kuzatuv.{module}.service"
    try:
        mod = importlib.import_module(name)
    except ImportError as exc:
        missing = getattr(exc, "name", None) or ""
        if missing and (missing == f"kuzatuv.{module}" or missing.startswith(f"kuzatuv.{module}.")):
            log.debug("Модуль %s недоступен — признак считается без его данных", module)
        else:
            log.warning("Не удалось импортировать %s: %s", name, exc)
        return None
    fn = getattr(mod, func_name, None)
    return fn if callable(fn) else None


async def _call(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    result = fn(*args, **kwargs)
    if inspect.isawaitable(result):
        result = await result
    return result


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, Mapping):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _as_value(item: Any) -> str | None:
    """Элемент улики graph: строка или объект/словарь с ``value``/``domain``/``name``."""
    if item is None:
        return None
    if isinstance(item, str):
        return item
    for key in ("value", "domain", "name", "code"):
        v = _get(item, key)
        if isinstance(v, str) and v:
            return v
    return None


def _status_value(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    v = _get(value, "status")
    return str(v) if v is not None else None


# =========================================================================== набор правил

_RULESET_CACHE: dict[int, CompiledRuleSet] = {}


def clear_rule_set_cache() -> None:
    """Сбросить кэш наборов правил процесса (обработчик ``rules.published.v1``)."""
    _RULESET_CACHE.clear()


async def load_rule_set(session: AsyncSession, version: int | None = None) -> CompiledRuleSet | None:
    """Набор правил knowledge: активный (``version=None``) или указанной версии; None — набор не опубликован."""
    if version is None:
        get_version = neighbor("knowledge", "get_active_version")
        if get_version is not None:
            version = await _call(get_version, session)
            if version is None:
                return None
    if version is not None and version in _RULESET_CACHE:
        return _RULESET_CACHE[version]
    if version is not None and (get_rs := neighbor("knowledge", "get_rule_set")) is not None:
        rs = await _call(get_rs, session, version)
    else:
        get_active = neighbor("knowledge", "get_active_rule_set")
        rs = await _call(get_active, session) if get_active is not None else None
    if rs is None:
        return None
    compiled = CompiledRuleSet.from_any(rs)
    _RULESET_CACHE[compiled.version] = compiled
    return compiled


# =========================================================================== OCR


def _word_in(word: Any) -> OcrWordIn | None:
    text_ = _get(word, "text") or _get(word, "word")
    bbox = _get(word, "bbox")
    if not text_ or bbox is None:
        return None
    try:
        box = tuple(int(round(float(v))) for v in list(bbox)[:4])
    except (TypeError, ValueError):
        return None
    if len(box) != 4:
        return None
    return OcrWordIn(text=str(text_), confidence=float(_get(word, "confidence", 1.0) or 0.0), bbox=box)  # type: ignore[arg-type]


async def ocr_images(session: AsyncSession, media: Sequence[str]) -> list[OcrImage]:
    """OCR картинок поста (``inference.service.ocr``) с кэшем ``classificator.ocr_cache`` по SHA-256."""
    shas = [m for m in dict.fromkeys(media or []) if isinstance(m, str) and m][:MAX_IMAGES]
    if not shas:
        return []
    cached = {
        row.media_sha256: row
        for row in (await session.execute(select(OcrCache).where(OcrCache.media_sha256.in_(shas)))).scalars()
    }
    out: list[OcrImage] = []
    ocr_fn = None
    for sha in shas:
        row = cached.get(sha)
        if row is not None:
            words = [w for w in (_word_in(x) for x in row.words or []) if w is not None]
            out.append(OcrImage(media_sha256=sha, words=words, model=row.model, version=row.version))
            continue
        if ocr_fn is None:
            ocr_fn = neighbor("inference", "ocr")
            if ocr_fn is None:
                break
        try:
            data = await get_blob_store().get(sha)
        except Exception as exc:  # noqa: BLE001 — картинки нет в хранилище: считаем без неё
            log.warning("OCR: картинка %s недоступна: %s", sha[:12], type(exc).__name__)
            continue
        try:
            raw = await asyncio.to_thread(ocr_fn, data)
        except Exception as exc:  # noqa: BLE001 — сбой OCR не должен ронять скоринг
            log.warning("OCR картинки %s не удался: %s", sha[:12], type(exc).__name__)
            continue
        raw = list(raw or [])
        words = [w for w in (_word_in(x) for x in raw) if w is not None]
        model = str(_get(raw[0], "model", "") or "") if raw else ""
        version = str(_get(raw[0], "version", "") or "") if raw else ""
        if not model:
            info = neighbor("inference", "model_info")
            try:
                mi = info().get("ocr") if info else None
            except Exception:  # noqa: BLE001
                mi = None
            model, version = str(_get(mi, "name", "") or ""), str(_get(mi, "version", "") or "")
        out.append(OcrImage(media_sha256=sha, words=words, model=model, version=version))
        if words or _ocr_engine_available():
            # пустой результат кэшируем, только если движок OCR есть (иначе после установки не перечитаем)
            await session.execute(
                pg_insert(OcrCache)
                .values(
                    media_sha256=sha,
                    words=[{"text": w.text, "confidence": w.confidence, "bbox": list(w.bbox)} for w in words],
                    model=model,
                    version=version,
                    created_at=utcnow(),
                )
                .on_conflict_do_nothing(index_elements=[OcrCache.media_sha256])
            )
    return out


def _ocr_engine_available() -> bool:
    avail = neighbor("inference", "available")
    if avail is None:
        return False
    try:
        return bool(avail().get("ocr"))
    except Exception:  # noqa: BLE001
        return False


# =========================================================================== сбор входов


async def _domain_checks(
    session: AsyncSession, own: Mapping[str, dict[str, Any]], evidence: Any, need: bool
) -> list[DomainCheck]:
    candidates: dict[str, dict[str, Any]] = {}

    def add(domain: str | None, match: dict[str, Any]) -> None:
        d = normalize_domain(domain)
        if d is None or d in TELEGRAM_HOSTS:
            return
        for p in parent_domains(d):
            candidates.setdefault(p, match)

    # конечные домены после редиректов (graph) — первыми, затем все домены улик поста
    for key in ("final_domains", "domains"):
        for d in _get(evidence, key, None) or []:
            value = _as_value(d)
            add(
                value,
                {"fragment": value, "source": "text", "kind": "final_domain" if key == "final_domains" else "domain"},
            )
    for d, match in own.items():
        add(d, match)
    domains = list(candidates)[:MAX_DOMAINS]
    is_blocked = neighbor("graph", "is_blocked_or_mirror") if need else None
    status_fn = neighbor("graph", "domain_status") if need else None
    out = []
    for d in domains:
        blocked = bool(await _call(is_blocked, session, d)) if is_blocked is not None else None
        status = _status_value(await _call(status_fn, session, d)) if status_fn is not None else None
        out.append(DomainCheck(domain=d, blocked=blocked, status=status, match=candidates[d]))
    return out


def _entity_variants(type_: str, value: str) -> list[str]:
    v = value.strip()
    if type_ == "bot":
        bare = v.lstrip("@")
        variants = [bare.lower(), v]  # graph хранит бота без «@» в нижнем регистре
    else:
        variants = [v, v.upper()]
    return list(dict.fromkeys(x for x in variants if x))


async def _entity_counts(session: AsyncSession, ex: Any, evidence: Any) -> list[EntityCount]:
    fn = neighbor("graph", "channels_count_for_entity")
    if fn is None:
        return []
    items: dict[tuple[str, str], tuple[str, dict[str, Any]]] = {}
    for value, match in ex.bots:
        items.setdefault(("bot", value.lstrip("@").lower()), (value, match))
    for value, match in ex.promos:
        items.setdefault(("promo", value.upper()), (value, match))
    for key, type_ in (("bots", "bot"), ("promos", "promo")):
        for item in _get(evidence, key, None) or []:
            value = _as_value(item)
            if not value:
                continue
            norm = value.lstrip("@").lower() if type_ == "bot" else value.upper()
            items.setdefault((type_, norm), (value, {"fragment": value, "source": "text", "kind": type_}))
    out = []
    for (type_, _norm), (value, match) in list(items.items())[:MAX_ENTITIES]:
        best = 0
        for variant in _entity_variants(type_, value):
            best = max(best, int(await _call(fn, session, type_, variant) or 0))
        out.append(EntityCount(type=type_, value=value, channels=best, match=match))
    return out


async def build_input(session: AsyncSession, post: Any, rs: CompiledRuleSet) -> ScoringInput:
    """Собрать входы скоринга поста: текст, OCR картинок, ссылки, данные graph и smart_search."""
    post_id = int(_get(post, "id"))
    images = await ocr_images(session, list(_get(post, "media", None) or []))
    segments = build_segments(_get(post, "text_raw"), images)
    ex = extract(segments, list(_get(post, "links", None) or []), _get(post, "username"))

    evidence: Any = None
    if (ev_fn := neighbor("graph", "get_post_evidence")) is not None:
        evidence = await _call(ev_fn, session, post_id)

    domain_checks = await _domain_checks(session, ex.domains, evidence, need=rs.has_feature("blocked_domain"))
    entities = await _entity_counts(session, ex, evidence) if rs.has_feature("shared_promo_or_bot") else []
    similarity = None
    if (
        rs.has_feature("similar_to_confirmed")
        and (sim_fn := neighbor("smart_search", "max_similarity_to_confirmed")) is not None
    ):
        similarity = await _call(sim_fn, session, post_id)

    return ScoringInput(
        text=_get(post, "text_raw"),
        links=list(_get(post, "links", None) or []),
        username=_get(post, "username"),
        has_reklama_mark=bool(_get(post, "has_reklama_mark", False)),
        ocr_images=images,
        domain_checks=domain_checks,
        similarity_to_confirmed=float(similarity) if similarity is not None else None,
        entity_counts=entities,
        segments=segments,
        extracted=ex,
    )


# =========================================================================== сигналы


def _signal_out(row: Signal) -> SignalOut:
    return SignalOut.model_validate(row)


def _canon(value: Any) -> str:
    return json.dumps(to_jsonable_python(value), sort_keys=True, ensure_ascii=False)


def _is_deleted(post: Any) -> bool:
    flag = _get(post, "is_deleted")
    if isinstance(flag, bool):
        return flag
    return _get(post, "deleted_to") is not None


async def _latest_row(session: AsyncSession, post_id: int) -> Signal | None:
    stmt = select(Signal).where(Signal.post_id == post_id).order_by(Signal.id.desc()).limit(1)
    return (await session.execute(stmt)).scalar_one_or_none()


def _same_result(prev: Signal, result: ScoringResult, version: int, deleted: bool) -> bool:
    return (
        prev.rule_set_version == version
        and prev.score == result.score
        and prev.status == result.status
        and bool((prev.context or {}).get("post_deleted", False)) == deleted
        and _canon(prev.features) == _canon(result.features)
    )


async def recompute(session: AsyncSession, post_id: int, *, reason: str = "manual") -> SignalOut | None:
    """Посчитать сигнал поста по активному набору правил; вернуть актуальный сигнал.

    None — поста нет (или это заглушка удалённого поста без текста и картинок) либо набор правил ещё не опубликован.
    """
    get_post = neighbor("collector", "get_post")
    post = await _call(get_post, session, post_id) if get_post is not None else None
    if post is None:
        log.info("Сигнал не посчитан: пост %s не найден", post_id)
        return None
    if _get(post, "is_stub", False) and not (_get(post, "text_raw") or _get(post, "media")):
        return None
    rs = await load_rule_set(session)
    if rs is None:
        log.warning("Сигнал поста %s не посчитан: в knowledge нет опубликованного набора правил", post_id)
        return None

    # один пост — один расчёт одновременно (два воркера не создадут два сигнала-«потомка» одного предыдущего)
    await session.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _LOCK_NS | (int(post_id) & 0xFFFFFFFFFFFF)})

    inp = await build_input(session, post, rs)
    result = score_post(inp, rs)
    deleted = _is_deleted(post)
    result.context["post_deleted"] = deleted

    prev = await _latest_row(session, post_id)
    if prev is not None and _same_result(prev, result, rs.version, deleted):
        return _signal_out(prev)

    row = Signal(
        post_id=post_id,
        score=result.score,
        status=result.status,
        rule_set_version=rs.version,
        features=to_jsonable_python(result.features),
        context=to_jsonable_python(result.context),
        reason=reason,
        created_at=utcnow(),
        recomputed_from=prev.id if prev is not None else None,
    )
    session.add(row)
    await session.flush()
    out = _signal_out(row)

    changed = prev is None or prev.status != row.status or prev.score != row.score
    if row.status == "red" and changed:
        await publish(
            session,
            AD_FLAGGED,
            f"post/{_get(post, 'username')}/{_get(post, 'message_id')}",
            {"post_id": post_id, "signal_id": row.id, "score": row.score, "rule_set_version": row.rule_set_version},
        )
    elif changed:
        # yellow попадает в очередь cases (7.4 п. 2); green обновляет уже заведённое дело (подозрение снято), но
        # новых дел не создаёт
        upsert = neighbor("cases", "upsert_from_signal")
        if upsert is not None:
            await _call(upsert, session, out)
        else:
            log.debug("cases.service.upsert_from_signal недоступен — жёлтый сигнал %s только в list_signals", row.id)
    return out


async def recompute_many(session: AsyncSession, post_ids: Iterable[int], *, reason: str = "manual") -> list[SignalOut]:
    out: list[SignalOut] = []
    for pid in dict.fromkeys(int(p) for p in post_ids if p is not None):
        sig = await recompute(session, pid, reason=reason)
        if sig is not None:
            out.append(sig)
    return out


async def get_signal(session: AsyncSession, signal_id: int) -> SignalOut | None:
    row = await session.get(Signal, signal_id)
    return _signal_out(row) if row is not None else None


async def get_latest_signal(session: AsyncSession, post_id: int) -> SignalOut | None:
    row = await _latest_row(session, post_id)
    return _signal_out(row) if row is not None else None


async def get_latest_signals(session: AsyncSession, post_ids: Iterable[int]) -> dict[int, SignalOut]:
    """Последний сигнал каждого поста: ``{post_id: SignalOut}`` (посты без сигнала пропускаются)."""
    ids = list(dict.fromkeys(int(p) for p in post_ids))
    if not ids:
        return {}
    stmt = (
        select(Signal)
        .where(Signal.post_id.in_(ids))
        .ext(distinct_on(Signal.post_id))
        .order_by(Signal.post_id, Signal.id.desc())
    )
    return {row.post_id: _signal_out(row) for row in (await session.execute(stmt)).scalars()}


async def get_signal_history(session: AsyncSession, post_id: int) -> list[SignalOut]:
    """Все сигналы поста, новые первыми (цепочка ``recomputed_from``)."""
    stmt = select(Signal).where(Signal.post_id == post_id).order_by(Signal.id.desc())
    return [_signal_out(r) for r in (await session.execute(stmt)).scalars()]


def _latest_subquery():  # type: ignore[no-untyped-def]
    return select(Signal.id).ext(distinct_on(Signal.post_id)).order_by(Signal.post_id, Signal.id.desc()).subquery()


async def list_signals(
    session: AsyncSession,
    status: str | Sequence[str] | None = None,
    min_score: int | None = None,
    limit: int = 100,
    offset: int = 0,
    newest: bool = False,
) -> list[SignalOut]:
    """Последние сигналы постов (по одному на пост), сортировка по баллу или (``newest``) сначала новые посты."""
    statuses = [status] if isinstance(status, str) else list(status or [])
    for s in statuses:
        if s not in SIGNAL_STATUSES:
            raise ValueError(f"Статус сигнала: {', '.join(SIGNAL_STATUSES)}")
    latest = _latest_subquery()
    stmt = select(Signal).where(Signal.id.in_(select(latest.c.id)))
    if statuses:
        stmt = stmt.where(Signal.status.in_(statuses))
    if min_score is not None:
        stmt = stmt.where(Signal.score >= int(min_score))
    order = (Signal.post_id.desc(),) if newest else (Signal.score.desc(), Signal.id.desc())
    stmt = stmt.order_by(*order).limit(limit).offset(offset)
    return [_signal_out(r) for r in (await session.execute(stmt)).scalars()]


async def signal_counts(session: AsyncSession) -> dict[str, int]:
    """Число постов по статусу последнего сигнала: ``{"green": …, "yellow": …, "red": …, "total": …}``."""
    latest = _latest_subquery()
    rows = (
        await session.execute(
            select(Signal.status, func.count()).where(Signal.id.in_(select(latest.c.id))).group_by(Signal.status)
        )
    ).all()
    out = {s: 0 for s in SIGNAL_STATUSES}
    out.update({status: int(n) for status, n in rows})
    out["total"] = sum(out[s] for s in SIGNAL_STATUSES)
    return out


async def posts_with_domain(session: AsyncSession, domain: str) -> list[int]:
    """Посты, в сигналах которых проверялся домен (для пересчёта на ``domain.status_changed.v1``)."""
    d = normalize_domain(domain)
    if d is None:
        return []
    stmt = select(Signal.post_id).where(Signal.context["domains"].has_key(d)).distinct().order_by(Signal.post_id)
    return [int(p) for p in (await session.execute(stmt)).scalars()]


async def posts_scored_before(session: AsyncSession, version: int, limit: int = 5000) -> list[int]:
    """Посты, последний сигнал которых посчитан по версии набора < ``version`` (новые посты первыми)."""
    latest = _latest_subquery()
    stmt = (
        select(Signal.post_id)
        .where(Signal.id.in_(select(latest.c.id)), Signal.rule_set_version < version)
        .order_by(Signal.post_id.desc())
        .limit(limit)
    )
    return [int(p) for p in (await session.execute(stmt)).scalars()]


async def posts_by_status(session: AsyncSession, statuses: Sequence[str], limit: int = 5000) -> list[int]:
    latest = _latest_subquery()
    stmt = (
        select(Signal.post_id)
        .where(Signal.id.in_(select(latest.c.id)), Signal.status.in_(list(statuses)))
        .order_by(Signal.post_id.desc())
        .limit(limit)
    )
    return [int(p) for p in (await session.execute(stmt)).scalars()]


# =========================================================================== метки (решения инспекторов)


def normalize_label(label: str) -> str:
    value = LABEL_ALIASES.get((label or "").strip().lower())
    if value is None:
        raise ValueError(f"Метка должна быть одной из: {', '.join(LABELS)} (или confirmed / dismissed)")
    return value


async def add_label(
    session: AsyncSession,
    post_id: int,
    label: str,
    by_user: str,
    *,
    case_id: int | None = None,
    reason: str | None = None,
) -> LabelOut:
    """Записать решение инспектора по посту (``violation``/``ok``; ``confirmed``/``dismissed`` — синонимы).

    Вызывает cases при решении по делу. Повтор той же метки по тому же делу новую строку не создаёт.
    """
    value = normalize_label(label)
    user = (by_user or "").strip()
    if not user:
        raise ValueError("Не указан пользователь, поставивший метку")
    if int(post_id) < 1:
        raise ValueError("Некорректный post_id")
    if case_id is not None:
        existing = (
            await session.execute(
                select(Label)
                .where(Label.post_id == post_id, Label.case_id == case_id)
                .order_by(Label.id.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if existing is not None and existing.label == value:
            return LabelOut.model_validate(existing)
    row = Label(post_id=post_id, label=value, by_user=user, at=utcnow(), case_id=case_id, reason=(reason or None))
    session.add(row)
    await session.flush()
    return LabelOut.model_validate(row)


async def get_labels(session: AsyncSession, post_id: int | None = None, limit: int = 500) -> list[LabelOut]:
    stmt = select(Label).order_by(Label.id.desc()).limit(limit)
    if post_id is not None:
        stmt = stmt.where(Label.post_id == post_id)
    return [LabelOut.model_validate(r) for r in (await session.execute(stmt)).scalars()]


async def latest_labels(session: AsyncSession) -> dict[int, LabelOut]:
    """Последняя метка каждого поста (материал для recalibrate)."""
    stmt = select(Label).ext(distinct_on(Label.post_id)).order_by(Label.post_id, Label.id.desc())
    return {r.post_id: LabelOut.model_validate(r) for r in (await session.execute(stmt)).scalars()}
