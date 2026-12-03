"""Публичные функции smart_search (раздел 7.2 ТЗ) — единственный вход для соседей.

| Функция | Что делает |
|---|---|
| ``index_post(s, post_id)`` | PDQ + CLIP + OCR картинок, MinHash текста, совпадения, группа, события (идемпотентно) |
| ``max_similarity_to_confirmed(s, post_id)`` | max сходство (0..100 %) картинок поста с креативами подтверждённых дел |
| ``similar_posts(s, post_id, limit)`` | похожие посты ``[{post_id, similarity, kind, level, …}]`` |
| ``get_group_for_post(s, post_id)`` / ``get_creative_group(s, group_id)`` | группа креативов (кампания) |
| ``list_creative_groups(s, …)`` | группы с числом постов и каналов |
| ``search_image(s, data, …)`` / ``search_text(s, q, …)`` | поиск по загруженной картинке / по тексту |
| ``record_case_decision(s, …)`` | решение по делу из ``case.confirmed.v1``/``case.dismissed.v1`` |

Сходство картинок: ``0.35 × (1 − hamming/256) + 0.65 × cosine(clip)`` в процентах (``similarity.py``), кандидаты
отбираются pgvector по CLIP (top-K, HNSW, cosine), затем считается точная формула. Текст: Jaccard по MinHash,
кандидаты — LSH-корзины (GIN ``&&``). Совпадение «та же кампания» (картинка ≥ 88 или текст ≥ 0.8) → пост в группу
(или новая группа) и ``creative.grouped.v1``; каналы из ссылок/упоминаний постов группы, которых нет в collector,
→ ``source.discovered.v1``.

Транзакцией владеет вызывающий (обработчик/API): здесь нет ``commit()``.
"""

from __future__ import annotations

import asyncio
import importlib
import io
import logging
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from types import ModuleType
from typing import Any

from sqlalchemy import case, delete, func, insert, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from kuzatuv.core.blob import BlobError, get_blob_store
from kuzatuv.core.db import utcnow
from kuzatuv.core.events import CREATIVE_GROUPED, SOURCE_DISCOVERED, publish
from kuzatuv.core.security import mask_phones_in_text
from kuzatuv.core.text import normalize

from . import similarity as sim
from .models import (
    CLIP_DIM,
    CaseDecision,
    CreativeGroup,
    CreativeGroupMember,
    DiscoveredSource,
    ImageIndex,
    ImagePost,
    Match,
    TextIndex,
)
from .schemas import CreativeGroupMemberOut as CreativeGroupMemberOut
from .schemas import CreativeGroupOut as CreativeGroupOut
from .schemas import CreativeGroupSummary as CreativeGroupSummary
from .schemas import GroupedEvent as GroupedEvent
from .schemas import ImageSearchHit as ImageSearchHit
from .schemas import ImageSearchOut as ImageSearchOut
from .schemas import IndexReport as IndexReport
from .schemas import SimilarPost as SimilarPost
from .schemas import SimilarPostsOut as SimilarPostsOut
from .schemas import TextSearchHit as TextSearchHit
from .schemas import TextSearchOut as TextSearchOut
from .similarity import IMAGE_PROBABLE_THRESHOLD as IMAGE_PROBABLE_THRESHOLD
from .similarity import IMAGE_SAME_THRESHOLD as IMAGE_SAME_THRESHOLD
from .similarity import TEXT_SAME_THRESHOLD as TEXT_SAME_THRESHOLD
from .similarity import image_level as image_level
from .similarity import image_similarity as image_similarity

log = logging.getLogger(__name__)

#: сколько ближайших по CLIP картинок досчитывать точной формулой
CANDIDATES_TOP_K = 50
#: ef_search HNSW (должен быть ≥ top-K, иначе индекс вернёт меньше кандидатов)
HNSW_EF_SEARCH = 100
#: максимум кандидатов по тексту из LSH-корзин / по вхождению запроса
TEXT_CANDIDATES_LIMIT = 200
#: короче — текст не склеивает посты в группу (короткие «Подробнее по ссылке» совпадают у всех).
# TODO(вопрос): порог подобран вручную (6 слов = 4 шингла по 3 слова); уточнить на реальных данных.
MIN_TEXT_WORDS = 6
#: предел размера картинки, загружаемой в поиск
MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_QUERY_CHARS = 2000
#: причина в source.discovered.v1 (CONVENTIONS §4.3): канал найден через совпадение креатива
DISCOVERY_REASON = "creative"

# username канала Telegram: 5–32 символа, латиница/цифры/«_», начинается с буквы
_MENTION_RE = re.compile(r"(?<![\w@/])@([A-Za-z][A-Za-z0-9_]{4,31})(?![A-Za-z0-9_])")
_TME_RE = re.compile(
    r"(?:https?://)?(?:www\.)?(?:t\.me|telegram\.me|telegram\.dog)/(?:s/)?([A-Za-z][A-Za-z0-9_]{4,31})(?![A-Za-z0-9_])",
    re.IGNORECASE,
)
_RESERVED_TME = frozenset(
    {
        "joinchat",
        "addstickers",
        "addemoji",
        "addtheme",
        "addlist",
        "share",
        "proxy",
        "socks",
        "setlanguage",
        "confirmphone",
        "login",
        "invoice",
        "boost",
        "contact",
        "giftcode",
    }
)


def _inference() -> ModuleType:
    """``kuzatuv.inference.service`` (ленивый импорт: модуль грузится и без соседа; в тестах подменяется)."""
    return importlib.import_module("kuzatuv.inference.service")


def _collector() -> ModuleType:
    return importlib.import_module("kuzatuv.collector.service")


def _model_name(result: Any) -> str:
    return f"{getattr(result, 'model', '') or ''} {getattr(result, 'version', '') or ''}".strip()


# --------------------------------------------------------------------------- признаки картинок


@dataclass(slots=True)
class _Image:
    """Признаки одной картинки (из inference или из image_index)."""

    sha256: str
    pdq: str
    pdq_quality: int
    variants: list[str]
    clip: list[float]
    ocr_text: str = ""
    models: dict[str, str] = field(default_factory=dict)

    @property
    def pdq_all(self) -> list[str]:
        return [self.pdq, *self.variants]


def _image_from_row(row: ImageIndex) -> _Image:
    return _Image(
        sha256=row.media_sha256,
        pdq=row.pdq,
        pdq_quality=row.pdq_quality,
        variants=list(row.pdq_variants or []),
        clip=[float(x) for x in row.clip],
        ocr_text=row.ocr_text or "",
        models=dict(row.models or {}),
    )


def _pdq_all_sync(inf: ModuleType, data: bytes) -> list[Any]:
    """PDQ полной картинки + обрезанных вариантов (``pdq_variants``); если функции нет — один ``pdq``."""
    variants_fn = getattr(inf, "pdq_variants", None)
    if variants_fn is not None:
        result = list(variants_fn(data))
        if result:
            return result
    return [inf.pdq(data)]


def _ocr_sync(inf: ModuleType, data: bytes) -> tuple[str, str]:
    """OCR-текст картинки и имя модели. Ошибка OCR не мешает индексации (пустой текст + WARNING)."""
    try:
        words = list(inf.ocr(data))
    except Exception as exc:  # noqa: BLE001 — OCR необязателен для поиска по картинке
        log.warning("smart_search: OCR не выполнен (%s)", type(exc).__name__)
        return "", ""
    text_value = " ".join(str(getattr(w, "text", "")) for w in words if getattr(w, "text", ""))
    return text_value, (_model_name(words[0]) if words else "")


def _compute_images_sync(images: list[tuple[str, bytes]], *, with_ocr: bool) -> tuple[dict[str, _Image], list[str]]:
    """PDQ (+варианты), CLIP батчем и OCR для списка ``(sha256, bytes)``. Возвращает (признаки, не удалось)."""
    inf = _inference()
    failed: list[str] = []
    pdqs: dict[str, list[Any]] = {}
    for sha, data in images:
        try:
            pdqs[sha] = _pdq_all_sync(inf, data)
        except Exception as exc:  # noqa: BLE001 — битая картинка не должна ронять обработку поста
            log.warning("smart_search: PDQ не посчитан для %s… (%s)", sha[:12], type(exc).__name__)
            failed.append(sha)
    ok = [(sha, data) for sha, data in images if sha in pdqs]
    if not ok:
        return {}, failed
    try:
        vectors = list(inf.clip_batch([data for _, data in ok]))
    except Exception:
        log.exception("smart_search: CLIP недоступен — картинки поста не проиндексированы")
        return {}, failed + [sha for sha, _ in ok]
    result: dict[str, _Image] = {}
    for (sha, data), vector in zip(ok, vectors, strict=True):
        if len(vector) != CLIP_DIM:
            log.warning("smart_search: CLIP вернул вектор длины %d для %s…", len(vector), sha[:12])
            failed.append(sha)
            continue
        first, *rest = pdqs[sha]
        bits, quality = first[0], int(first[1])
        ocr_text, ocr_model = _ocr_sync(inf, data) if with_ocr else ("", "")
        models = {"pdq": _model_name(first), "clip": _model_name(vector)}
        if ocr_model:
            models["ocr"] = ocr_model
        result[sha] = _Image(
            sha256=sha,
            pdq=str(bits),
            pdq_quality=max(0, min(100, quality)),
            variants=[str(v[0]) for v in rest],
            clip=[float(x) for x in vector],
            ocr_text=ocr_text,
            models={k: v for k, v in models.items() if v},
        )
    return result, failed


def _validate_image(data: bytes) -> None:
    if not data:
        raise ValueError("Пустой файл")
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError(f"Файл больше {MAX_IMAGE_BYTES // (1024 * 1024)} МБ")
    from PIL import Image, UnidentifiedImageError

    try:
        with Image.open(io.BytesIO(data)) as img:
            img.verify()
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as exc:
        raise ValueError("Файл не является изображением") from exc


# --------------------------------------------------------------------------- кандидаты по картинкам


async def _set_ef_search(session: AsyncSession) -> None:
    await session.execute(text(f"SET LOCAL hnsw.ef_search = {int(HNSW_EF_SEARCH)}"))


@dataclass(slots=True)
class _ImageHit:
    sha256: str
    similarity: float
    hamming: int
    cosine: float


async def _image_neighbours(
    session: AsyncSession, image: _Image, *, top_k: int = CANDIDATES_TOP_K, include_self: bool = False
) -> list[_ImageHit]:
    """Ближайшие по CLIP картинки (pgvector, cosine, top-K) → точная формула 7.2."""
    distance = ImageIndex.clip.cosine_distance(image.clip)
    stmt = select(ImageIndex.media_sha256, ImageIndex.pdq, ImageIndex.pdq_variants, distance.label("dist"))
    if not include_self:
        stmt = stmt.where(ImageIndex.media_sha256 != image.sha256)
    rows = (await session.execute(stmt.order_by(distance).limit(top_k))).all()
    hits: list[_ImageHit] = []
    for sha, pdq, variants, dist in rows:
        cos = max(-1.0, min(1.0, 1.0 - float(dist)))
        ham = sim.hamming(image.pdq_all, [pdq, *(variants or [])])
        hits.append(_ImageHit(sha, sim.combine(ham, cos), ham, round(cos, 6)))
    return hits


async def _posts_with_images(session: AsyncSession, shas: Iterable[str]) -> dict[str, list[int]]:
    wanted = list(dict.fromkeys(shas))
    if not wanted:
        return {}
    rows = (
        await session.execute(
            select(ImagePost.media_sha256, ImagePost.post_id)
            .where(ImagePost.media_sha256.in_(wanted))
            .order_by(ImagePost.post_id)
        )
    ).all()
    result: dict[str, list[int]] = {}
    for sha, post_id in rows:
        result.setdefault(sha, []).append(post_id)
    return result


async def _post_images(session: AsyncSession, post_id: int) -> list[_Image]:
    rows = (
        (
            await session.execute(
                select(ImageIndex)
                .join(ImagePost, ImagePost.media_sha256 == ImageIndex.media_sha256)
                .where(ImagePost.post_id == post_id)
                .order_by(ImagePost.position)
            )
        )
        .scalars()
        .all()
    )
    return [_image_from_row(r) for r in rows]


async def _group_ids(session: AsyncSession, post_ids: Iterable[int]) -> dict[int, int]:
    ids = list(dict.fromkeys(int(p) for p in post_ids))
    if not ids:
        return {}
    rows = (
        await session.execute(
            select(CreativeGroupMember.post_id, CreativeGroupMember.group_id).where(
                CreativeGroupMember.post_id.in_(ids)
            )
        )
    ).all()
    return {p: g for p, g in rows}


async def _posts_by_id(session: AsyncSession, post_ids: Iterable[int]) -> dict[int, Any]:
    ids = list(dict.fromkeys(int(p) for p in post_ids))
    if not ids:
        return {}
    try:
        collector = _collector()
    except ImportError:  # pragma: no cover — collector всегда есть в сборке
        log.warning("smart_search: collector недоступен — посты без канала")
        return {}
    return {p.id: p for p in await collector.get_posts(session, ids)}


# --------------------------------------------------------------------------- индексация поста (post.captured.v1)


async def index_post(session: AsyncSession, post_id: int) -> IndexReport:
    """Проиндексировать пост и склеить его с кампанией. Идемпотентно: повтор не создаёт дублей и событий.

    1. Для каждой картинки поста (sha256 из ``collector`` → байты из BlobStore): PDQ (+ обрезанные варианты),
       CLIP-эмбеддинг, OCR-текст — через ``inference.service``; уже известная картинка не пересчитывается.
    2. MinHash (128 перестановок, шинглы по 3 слова) нормализованного текста поста + OCR-текста картинок.
    3. Кандидаты: pgvector по CLIP (top-K) → формула 7.2; текст — LSH-корзины → Jaccard по MinHash.
    4. Совпадения ≥ 72 % / Jaccard ≥ 0.8 → ``matches``; «та же кампания» → группа + ``creative.grouped.v1``.
    5. Каналы из ссылок/упоминаний постов группы, которых нет в collector → ``source.discovered.v1``.
    """
    post = await _collector().get_post(session, post_id)
    if post is None or getattr(post, "is_stub", False):
        log.info("smart_search: пост %s не найден или заглушка — индексировать нечего", post_id)
        return IndexReport(post_id=post_id, found=False)

    media = [m for m in dict.fromkeys(post.media or []) if isinstance(m, str) and m]
    report = IndexReport(post_id=post_id, images_total=len(media))
    images = await _index_images(session, post_id, media, report)

    minhash_value, words = await _index_text(session, post_id, post.text_raw or "", images)
    report.text_indexed = True

    image_matches = await _find_image_matches(session, post_id, images)
    text_matches = await _find_text_matches(session, post_id, minhash_value, words)
    await _store_matches(session, post_id, image_matches, text_matches)

    strong: dict[int, tuple[float, str]] = {}
    for other, hit in image_matches.items():
        if hit[0] >= sim.IMAGE_SAME_THRESHOLD:
            strong[other] = (hit[0], "image")
    for other, jac in text_matches.items():
        pct = round(jac * 100.0, 4)
        if other not in strong or pct > strong[other][0]:
            strong[other] = (pct, "text")

    group_id, grouped = await _assign_group(session, post_id, strong)
    report.group_id = group_id
    report.grouped = grouped
    for event in grouped:
        await publish(
            session,
            CREATIVE_GROUPED,
            f"group/{event.group_id}",
            {
                "group_id": event.group_id,
                "post_id": event.post_id,
                "similarity": round(event.similarity / 100.0, 6),
                "kind": event.kind,
                "matched_post_id": event.matched_post_id,
            },
        )

    newly_grouped = [e.post_id for e in grouped]
    if newly_grouped and group_id is not None:
        report.discovered = await _discover_sources(session, group_id, newly_grouped, current=post)

    report.matches = _similar_from_raw(image_matches, text_matches, await _group_ids(session, strong))
    return report


async def _index_images(session: AsyncSession, post_id: int, media: list[str], report: IndexReport) -> list[_Image]:
    if not media:
        return []
    existing = {
        row.media_sha256: _image_from_row(row)
        for row in (await session.execute(select(ImageIndex).where(ImageIndex.media_sha256.in_(media)))).scalars()
    }
    store = get_blob_store()
    to_compute: list[tuple[str, bytes]] = []
    for sha in media:
        if sha in existing:
            continue
        try:
            to_compute.append((sha, await store.get(sha)))
        except (BlobError, KeyError, ValueError) as exc:
            log.warning("smart_search: картинка %s… поста %s недоступна (%s)", sha[:12], post_id, type(exc).__name__)
            report.images_failed += 1

    computed, failed = await asyncio.to_thread(_compute_images_sync, to_compute, with_ocr=True)
    report.images_failed += len(failed)
    for image in computed.values():
        await session.execute(
            pg_insert(ImageIndex)
            .values(
                media_sha256=image.sha256,
                post_id=post_id,
                pdq=image.pdq,
                pdq_quality=image.pdq_quality,
                clip=image.clip,
                pdq_variants=image.variants,
                ocr_text=image.ocr_text or None,
                models=image.models,
                created_at=utcnow(),
            )
            .on_conflict_do_nothing(index_elements=[ImageIndex.media_sha256])
        )
    report.images_indexed = len(computed)
    report.images_reused = len(existing)

    known = {**existing, **computed}
    images: list[_Image] = []
    for position, sha in enumerate(media):
        if sha not in known:
            continue
        await session.execute(
            pg_insert(ImagePost)
            .values(post_id=post_id, media_sha256=sha, position=position, created_at=utcnow())
            .on_conflict_do_nothing(index_elements=[ImagePost.post_id, ImagePost.media_sha256])
        )
        images.append(known[sha])
    return images


def normalize_for_index(text_value: str) -> str:
    """Текст для MinHash: телефоны маскируются (в индексе нет телефонов в открытом виде), затем
    ``core.text.normalize(...).clean`` (транслитерация, нижний регистр, деобфускация)."""
    return normalize(mask_phones_in_text(text_value or "")).clean


async def _index_text(
    session: AsyncSession, post_id: int, text_raw: str, images: Sequence[_Image]
) -> tuple[bytes, int]:
    ocr_parts = [img.ocr_text for img in images if img.ocr_text]
    text_norm = normalize_for_index(" ".join([text_raw, *ocr_parts]))
    minhash_value = _inference().minhash(text_norm)
    bands = sim.lsh_bands(minhash_value)
    words = len(text_norm.split())
    now = utcnow()
    values = {
        "minhash": bytes(minhash_value),
        "text_norm": text_norm,
        "words": words,
        "lsh_bands": bands,
        "model": _model_name(minhash_value),
        "updated_at": now,
    }
    await session.execute(
        pg_insert(TextIndex)
        .values(post_id=post_id, created_at=now, **values)
        .on_conflict_do_update(index_elements=[TextIndex.post_id], set_=values)
    )
    return bytes(minhash_value), words


async def _find_image_matches(
    session: AsyncSession, post_id: int, images: Sequence[_Image]
) -> dict[int, tuple[float, str, str]]:
    """Похожие посты по картинкам: ``{post_id: (similarity %, своя картинка, чужая картинка)}``, только ≥ 72."""
    best: dict[int, tuple[float, str, str]] = {}
    if not images:
        return best
    await _set_ef_search(session)
    for image in images:
        hits = [_ImageHit(image.sha256, 100.0, 0, 1.0)]  # тот же файл в других постах
        hits += [h for h in await _image_neighbours(session, image) if h.similarity >= sim.IMAGE_PROBABLE_THRESHOLD]
        posts = await _posts_with_images(session, [h.sha256 for h in hits])
        for hit in hits:
            for other in posts.get(hit.sha256, []):
                if other == post_id:
                    continue
                if other not in best or hit.similarity > best[other][0]:
                    best[other] = (hit.similarity, image.sha256, hit.sha256)
    return best


async def _find_text_matches(session: AsyncSession, post_id: int, minhash_value: bytes, words: int) -> dict[int, float]:
    """Посты с той же формулировкой: Jaccard по MinHash ≥ 0.8 (кандидаты — общие LSH-корзины)."""
    if words < MIN_TEXT_WORDS:
        return {}
    bands = sim.lsh_bands(minhash_value)
    if not bands:
        return {}
    rows = (
        await session.execute(
            select(TextIndex.post_id, TextIndex.minhash)
            .where(
                TextIndex.lsh_bands.overlap(bands),
                TextIndex.post_id != post_id,
                TextIndex.words >= MIN_TEXT_WORDS,
            )
            .limit(TEXT_CANDIDATES_LIMIT)
        )
    ).all()
    inf = _inference()
    result: dict[int, float] = {}
    for other, other_hash in rows:
        jac = float(inf.jaccard(minhash_value, other_hash))
        if sim.is_same_text(jac):
            result[other] = round(jac, 6)
    return result


async def _store_matches(
    session: AsyncSession,
    post_id: int,
    image_matches: dict[int, tuple[float, str, str]],
    text_matches: dict[int, float],
) -> None:
    rows: dict[tuple[int, int, str], dict[str, Any]] = {}
    now = utcnow()
    for other, (value, own_sha, other_sha) in image_matches.items():
        level = sim.image_level(value)
        for a, b, sa, sb in ((post_id, other, own_sha, other_sha), (other, post_id, other_sha, own_sha)):
            rows[(a, b, "image")] = {
                "post_id": a,
                "other_post_id": b,
                "kind": "image",
                "similarity": value,
                "level": level,
                "media_sha256": sa,
                "other_media_sha256": sb,
                "created_at": now,
            }
    for other, jac in text_matches.items():
        for a, b in ((post_id, other), (other, post_id)):
            rows[(a, b, "text")] = {
                "post_id": a,
                "other_post_id": b,
                "kind": "text",
                "similarity": round(jac * 100.0, 4),
                "level": "same",
                "media_sha256": None,
                "other_media_sha256": None,
                "created_at": now,
            }
    if not rows:
        return
    stmt = pg_insert(Match).values(list(rows.values()))
    better = stmt.excluded.similarity > Match.similarity
    await session.execute(
        stmt.on_conflict_do_update(
            index_elements=[Match.post_id, Match.other_post_id, Match.kind],
            set_={
                "similarity": func.greatest(Match.similarity, stmt.excluded.similarity),
                "level": case((better, stmt.excluded.level), else_=Match.level),
                "media_sha256": case((better, stmt.excluded.media_sha256), else_=Match.media_sha256),
                "other_media_sha256": case((better, stmt.excluded.other_media_sha256), else_=Match.other_media_sha256),
            },
        )
    )


async def _assign_group(
    session: AsyncSession, post_id: int, strong: dict[int, tuple[float, str]]
) -> tuple[int | None, list[GroupedEvent]]:
    """Добавить пост и его совпадения «та же кампания» в группу (или создать её); несколько групп — слить в
    старейшую. Возвращает ``(group_id, события о новых/перенесённых участниках)``."""
    if not strong:
        return (await _group_ids(session, [post_id])).get(post_id), []
    membership = await _group_ids(session, [post_id, *strong])
    groups = sorted(set(membership.values()))
    now = utcnow()
    events: list[GroupedEvent] = []
    if not groups:
        group_id = (
            await session.execute(
                insert(CreativeGroup).values(created_at=now, updated_at=now).returning(CreativeGroup.id)
            )
        ).scalar_one()
    else:
        group_id = groups[0]
        merged = groups[1:]
        if merged:
            moved = (
                await session.execute(
                    update(CreativeGroupMember)
                    .where(CreativeGroupMember.group_id.in_(merged))
                    .values(group_id=group_id)
                    .returning(
                        CreativeGroupMember.post_id,
                        CreativeGroupMember.similarity,
                        CreativeGroupMember.kind,
                        CreativeGroupMember.matched_post_id,
                    )
                )
            ).all()
            await session.execute(delete(CreativeGroup).where(CreativeGroup.id.in_(merged)))
            events += [
                GroupedEvent(group_id=group_id, post_id=p, similarity=s, kind=k, matched_post_id=m)
                for p, s, k, m in sorted(moved)
            ]
            log.info("smart_search: группы %s слиты в группу %s", merged, group_id)

    best_other, (best_sim, best_kind) = max(strong.items(), key=lambda kv: (kv[1][0], -kv[0]))
    candidates: list[tuple[int, float, str, int]] = []
    if post_id not in membership:
        candidates.append((post_id, best_sim, best_kind, best_other))
    for other, (value, kind) in sorted(strong.items()):
        if other not in membership:
            candidates.append((other, value, kind, post_id))
    for member_id, value, kind, matched in candidates:
        inserted = (
            await session.execute(
                pg_insert(CreativeGroupMember)
                .values(
                    group_id=group_id,
                    post_id=member_id,
                    similarity=value,
                    kind=kind,
                    matched_post_id=matched,
                    added_at=now,
                )
                .on_conflict_do_nothing()
                .returning(CreativeGroupMember.post_id)
            )
        ).scalar_one_or_none()
        if inserted is not None:
            events.append(
                GroupedEvent(group_id=group_id, post_id=member_id, similarity=value, kind=kind, matched_post_id=matched)
            )
    if events:
        await session.execute(update(CreativeGroup).where(CreativeGroup.id == group_id).values(updated_at=now))
    return group_id, events


# --------------------------------------------------------------------------- source.discovered.v1


def _tme_username(value: str) -> str | None:
    m = _TME_RE.search(value or "")
    if not m:
        return None
    name = m.group(1).lower()
    return None if name in _RESERVED_TME else name


def mentioned_channels(post: Any) -> list[tuple[str, str]]:
    """Каналы из ссылок ``t.me/<канал>`` и упоминаний ``@канал`` поста: ``[(username, via)]``,
    ``via`` ∈ ``link``/``mention``/``forward`` (упоминание, найденное collector'ом вне текста — пересылка).
    Боты (``…bot``) и сам канал поста пропускаются."""
    own = (getattr(post, "username", "") or "").lower()
    text_raw = getattr(post, "text_raw", "") or ""
    found: dict[str, str] = {}

    def add(name: str | None, via: str) -> None:
        if not name:
            return
        low = name.lower().lstrip("@")
        if low == own or low.endswith("bot") or low in _RESERVED_TME or low in found:
            return
        if not re.fullmatch(r"[a-z][a-z0-9_]{4,31}", low):
            return
        found[low] = via

    for link in getattr(post, "links", None) or []:
        add(_tme_username(str(link)), "link")
    for m in _TME_RE.finditer(text_raw):
        add(m.group(1) if m.group(1).lower() not in _RESERVED_TME else None, "link")
    for m in _MENTION_RE.finditer(text_raw):
        add(m.group(1), "mention")
    for name in getattr(post, "mentions", None) or []:
        add(str(name), "forward")
    return list(found.items())


async def _discover_sources(session: AsyncSession, group_id: int, post_ids: list[int], *, current: Any) -> list[str]:
    """Для постов, только что попавших в группу: каналы из их ссылок/упоминаний, которых нет в
    ``collector.channels`` → ``source.discovered.v1`` (один раз на канал)."""
    posts = await _posts_by_id(session, [p for p in post_ids if p != current.id])
    if current.id in post_ids:
        posts[current.id] = current
    collector = _collector()
    discovered: list[str] = []
    for pid in post_ids:
        post = posts.get(pid)
        if post is None:
            continue
        for username, via in mentioned_channels(post):
            if await collector.get_channel_by_username(session, username) is not None:
                continue
            inserted = (
                await session.execute(
                    pg_insert(DiscoveredSource)
                    .values(username=username, post_id=pid, via=via, created_at=utcnow())
                    .on_conflict_do_nothing(index_elements=[DiscoveredSource.username])
                    .returning(DiscoveredSource.username)
                )
            ).scalar_one_or_none()
            if inserted is None:
                continue
            await publish(
                session,
                SOURCE_DISCOVERED,
                f"channel/{username}",
                {"username": username, "reason": DISCOVERY_REASON, "post_id": pid, "via": via, "group_id": group_id},
            )
            discovered.append(username)
            log.info("smart_search: новый канал %s (через %s) в посте %s группы %s", username, via, pid, group_id)
    return discovered


# --------------------------------------------------------------------------- похожие и группы (для соседей)


def _similar_from_raw(
    image_matches: dict[int, tuple[float, str, str]], text_matches: dict[int, float], groups: dict[int, int]
) -> list[SimilarPost]:
    rows: list[tuple[int, str, float, str]] = []
    for other, (value, _own, _other) in image_matches.items():
        rows.append((other, "image", value, sim.image_level(value)))
    for other, jac in text_matches.items():
        rows.append((other, "text", round(jac * 100.0, 4), "same"))
    return _aggregate_similar(rows, groups, {})


def _aggregate_similar(
    rows: Iterable[tuple[int, str, float, str]], groups: dict[int, int], posts: dict[int, Any]
) -> list[SimilarPost]:
    by_post: dict[int, dict[str, tuple[float, str]]] = {}
    for other, kind, value, level in rows:
        by_post.setdefault(other, {})[kind] = (value, level)
    items: list[SimilarPost] = []
    for other, kinds in by_post.items():
        kind, (value, level) = max(kinds.items(), key=lambda kv: (kv[1][1] == "same", kv[1][0]))
        post = posts.get(other)
        items.append(
            SimilarPost(
                post_id=other,
                similarity=value,
                kind=kind,  # type: ignore[arg-type]
                level=level,  # type: ignore[arg-type]
                level_label=sim.level_label(level),
                kinds=sorted(kinds),  # type: ignore[arg-type]
                image_similarity=kinds["image"][0] if "image" in kinds else None,
                text_jaccard=round(kinds["text"][0] / 100.0, 6) if "text" in kinds else None,
                group_id=groups.get(other),
                channel_id=getattr(post, "channel_id", None),
                username=getattr(post, "username", None),
                permalink=getattr(post, "permalink", None),
                published_at=getattr(post, "published_at", None),
            )
        )
    items.sort(key=lambda i: (i.level != "same", -i.similarity, i.post_id))
    return items


async def similar_posts(session: AsyncSession, post_id: int, limit: int = 20) -> list[SimilarPost]:
    """Похожие на пост (по картинке ≥ 72 % и по тексту Jaccard ≥ 0.8): ``[{post_id, similarity, kind, level, …}]``.

    ``similarity`` — проценты (текст: Jaccard × 100); ``level`` — ``same`` (та же кампания) или ``probable``
    (72–88, вероятно та же). Сначала ``same``, затем по убыванию сходства.
    """
    rows = (
        await session.execute(
            select(Match.other_post_id, Match.kind, Match.similarity, Match.level).where(Match.post_id == post_id)
        )
    ).all()
    if not rows:
        return []
    others = list(dict.fromkeys(r[0] for r in rows))
    groups = await _group_ids(session, others)
    items = _aggregate_similar(rows, groups, {})[: max(1, int(limit))]
    posts = await _posts_by_id(session, [i.post_id for i in items])
    for item in items:
        post = posts.get(item.post_id)
        if post is not None:
            item.channel_id = post.channel_id
            item.username = post.username
            item.permalink = post.permalink
            item.published_at = post.published_at
    return items


async def similar_posts_out(session: AsyncSession, post_id: int, limit: int = 20) -> SimilarPostsOut:
    """То же, что ``similar_posts``, + группа самого поста (для API/карточки)."""
    return SimilarPostsOut(
        post_id=post_id,
        group_id=(await _group_ids(session, [post_id])).get(post_id),
        items=await similar_posts(session, post_id, limit),
    )


async def get_creative_group(session: AsyncSession, group_id: int) -> CreativeGroupOut | None:
    """Группа креативов (кампания): участники с каналами и ссылками, число каналов."""
    group = await session.get(CreativeGroup, group_id)
    if group is None:
        return None
    members = (
        (
            await session.execute(
                select(CreativeGroupMember)
                .where(CreativeGroupMember.group_id == group_id)
                .order_by(CreativeGroupMember.added_at, CreativeGroupMember.post_id)
            )
        )
        .scalars()
        .all()
    )
    posts = await _posts_by_id(session, [m.post_id for m in members])
    out_members: list[CreativeGroupMemberOut] = []
    channels: list[str] = []
    for m in members:
        post = posts.get(m.post_id)
        username = getattr(post, "username", None)
        if username and username not in channels:
            channels.append(username)
        out_members.append(
            CreativeGroupMemberOut(
                post_id=m.post_id,
                similarity=m.similarity,
                kind=m.kind,  # type: ignore[arg-type]
                matched_post_id=m.matched_post_id,
                added_at=m.added_at,
                channel_id=getattr(post, "channel_id", None),
                username=username,
                permalink=getattr(post, "permalink", None),
                published_at=getattr(post, "published_at", None),
            )
        )
    return CreativeGroupOut(
        id=group.id,
        created_at=group.created_at,
        updated_at=group.updated_at,
        size=len(out_members),
        channels_count=len(channels),
        channels=channels,
        members=out_members,
    )


async def get_group_for_post(session: AsyncSession, post_id: int) -> CreativeGroupOut | None:
    """Группа, в которую входит пост (или ``None``)."""
    group_id = (await _group_ids(session, [post_id])).get(post_id)
    return await get_creative_group(session, group_id) if group_id is not None else None


async def list_creative_groups(
    session: AsyncSession, *, min_size: int = 2, limit: int = 100, offset: int = 0
) -> list[CreativeGroupSummary]:
    """Группы креативов, сначала крупные и свежие."""
    size = func.count(CreativeGroupMember.post_id)
    rows = (
        await session.execute(
            select(
                CreativeGroup.id,
                CreativeGroup.created_at,
                CreativeGroup.updated_at,
                size.label("size"),
                func.array_agg(CreativeGroupMember.post_id).label("post_ids"),
            )
            .join(CreativeGroupMember, CreativeGroupMember.group_id == CreativeGroup.id)
            .group_by(CreativeGroup.id)
            .having(size >= max(1, int(min_size)))
            .order_by(size.desc(), CreativeGroup.updated_at.desc(), CreativeGroup.id.desc())
            .offset(max(0, int(offset)))
            .limit(max(1, min(int(limit), 500)))
        )
    ).all()
    posts = await _posts_by_id(session, [p for r in rows for p in r.post_ids])
    result: list[CreativeGroupSummary] = []
    for r in rows:
        ids = sorted(r.post_ids)
        channels = {posts[p].username for p in ids if p in posts}
        result.append(
            CreativeGroupSummary(
                id=r.id,
                created_at=r.created_at,
                updated_at=r.updated_at,
                size=r.size,
                channels_count=len(channels),
                post_ids=ids,
            )
        )
    return result


async def max_similarity_to_confirmed(session: AsyncSession, post_id: int) -> float | None:
    """Максимальное сходство (0..100 %, формула 7.2) картинок поста с креативами подтверждённых дел.

    ``None`` — у поста нет проиндексированных картинок или нет подтверждённых дел с картинками. Сам пост
    (если его дело подтверждено) не учитывается. Для признака ``similar_to_confirmed`` (порог ≥ 88).
    """
    images = await _post_images(session, post_id)
    if not images:
        return None
    confirmed = select(CaseDecision.post_id).where(CaseDecision.status == "confirmed", CaseDecision.post_id != post_id)
    confirmed_images = select(ImagePost.media_sha256).where(ImagePost.post_id.in_(confirmed))
    best: float | None = None
    for image in images:
        distance = ImageIndex.clip.cosine_distance(image.clip)
        rows = (
            await session.execute(
                select(ImageIndex.pdq, ImageIndex.pdq_variants, distance.label("dist")).where(
                    ImageIndex.media_sha256.in_(confirmed_images)
                )
            )
        ).all()
        for pdq, variants, dist in rows:
            cos = max(-1.0, min(1.0, 1.0 - float(dist)))
            value = sim.combine(sim.hamming(image.pdq_all, [pdq, *(variants or [])]), cos)
            best = value if best is None else max(best, value)
    return best


async def record_case_decision(
    session: AsyncSession,
    case_id: int,
    post_id: int,
    status: str,
    *,
    signal_id: int | None = None,
    decided_at: datetime | None = None,
) -> None:
    """Запомнить решение по делу (``confirmed``/``dismissed``); более раннее событие не перетирает позднее."""
    if status not in ("confirmed", "dismissed"):
        raise ValueError(f"Недопустимый статус решения: {status!r}")
    moment = decided_at or utcnow()
    stmt = pg_insert(CaseDecision).values(
        case_id=case_id, post_id=post_id, signal_id=signal_id, status=status, decided_at=moment, updated_at=utcnow()
    )
    await session.execute(
        stmt.on_conflict_do_update(
            index_elements=[CaseDecision.case_id],
            set_={
                "post_id": stmt.excluded.post_id,
                "signal_id": stmt.excluded.signal_id,
                "status": stmt.excluded.status,
                "decided_at": stmt.excluded.decided_at,
                "updated_at": stmt.excluded.updated_at,
            },
            where=CaseDecision.decided_at <= stmt.excluded.decided_at,
        )
    )


async def confirmed_post_ids(session: AsyncSession) -> list[int]:
    """Посты подтверждённых дел (по последним известным решениям)."""
    rows = await session.execute(
        select(CaseDecision.post_id).where(CaseDecision.status == "confirmed").distinct().order_by(CaseDecision.post_id)
    )
    return [r[0] for r in rows]


# --------------------------------------------------------------------------- поиск (API)


async def search_image(
    session: AsyncSession,
    data: bytes,
    *,
    limit: int = 20,
    min_similarity: float = sim.IMAGE_PROBABLE_THRESHOLD,
) -> ImageSearchOut:
    """Поиск постов по загруженной картинке: CLIP top-K (pgvector) → формула 7.2; по посту — лучшая картинка."""
    _validate_image(data)
    from kuzatuv.core.blob import sha256_hex

    sha = sha256_hex(data)
    computed, _failed = await asyncio.to_thread(_compute_images_sync, [(sha, data)], with_ocr=False)
    if sha not in computed:
        raise ValueError("Не удалось вычислить признаки изображения (PDQ/CLIP)")
    image = computed[sha]
    limit = max(1, min(int(limit), 100))
    await _set_ef_search(session)
    hits = await _image_neighbours(session, image, top_k=max(CANDIDATES_TOP_K, limit * 3), include_self=True)
    hits = [h for h in hits if h.similarity >= min_similarity]
    posts = await _posts_with_images(session, [h.sha256 for h in hits])
    best: dict[int, _ImageHit] = {}
    for hit in hits:
        for post_id in posts.get(hit.sha256, []):
            if post_id not in best or hit.similarity > best[post_id].similarity:
                best[post_id] = hit
    ordered = sorted(best.items(), key=lambda kv: (-kv[1].similarity, kv[0]))[:limit]
    groups = await _group_ids(session, [p for p, _ in ordered])
    items = [
        ImageSearchHit(
            post_id=post_id,
            media_sha256=hit.sha256,
            similarity=hit.similarity,
            level=sim.image_level(hit.similarity),
            level_label=sim.level_label(sim.image_level(hit.similarity)),
            hamming=hit.hamming,
            cosine=hit.cosine,
            group_id=groups.get(post_id),
        )
        for post_id, hit in ordered
    ]
    return ImageSearchOut(media_sha256=sha, models=image.models, min_similarity=min_similarity, items=items)


def _snippet(text_norm: str, query: str, width: int = 200) -> str:
    idx = text_norm.find(query) if query else -1
    start = max(0, idx - 60) if idx >= 0 else 0
    part = text_norm[start : start + width]
    return ("…" if start > 0 else "") + part + ("…" if start + width < len(text_norm) else "")


async def search_text(session: AsyncSession, q: str, *, limit: int = 20) -> TextSearchOut:
    """Поиск по тексту: Jaccard по MinHash (LSH-кандидаты; ≥ 0.8 — та же формулировка) + вхождение запроса
    в нормализованный текст поста (короткие запросы)."""
    query = (q or "").strip()
    if not query:
        raise ValueError("Пустой запрос")
    if len(query) > MAX_QUERY_CHARS:
        raise ValueError(f"Запрос длиннее {MAX_QUERY_CHARS} символов")
    query_norm = normalize_for_index(query)
    if not query_norm:
        return TextSearchOut(query_norm="", items=[])
    limit = max(1, min(int(limit), 100))
    minhash_value = bytes(_inference().minhash(query_norm))
    bands = sim.lsh_bands(minhash_value)
    candidates: dict[int, tuple[bytes, str]] = {}
    if bands:
        rows = (
            await session.execute(
                select(TextIndex.post_id, TextIndex.minhash, TextIndex.text_norm)
                .where(TextIndex.lsh_bands.overlap(bands))
                .limit(TEXT_CANDIDATES_LIMIT)
            )
        ).all()
        candidates.update({p: (m, t) for p, m, t in rows})
    rows = (
        await session.execute(
            select(TextIndex.post_id, TextIndex.minhash, TextIndex.text_norm)
            .where(TextIndex.text_norm.contains(query_norm, autoescape=True))
            .order_by(TextIndex.post_id.desc())
            .limit(TEXT_CANDIDATES_LIMIT)
        )
    ).all()
    candidates.update({p: (m, t) for p, m, t in rows})
    inf = _inference()
    scored: list[tuple[int, float, bool, str]] = []
    for post_id, (other_hash, text_norm) in candidates.items():
        jac = round(float(inf.jaccard(minhash_value, other_hash)), 6)
        contains = query_norm in text_norm
        if jac <= 0.0 and not contains:
            continue
        scored.append((post_id, jac, contains, text_norm))
    scored.sort(key=lambda r: (not sim.is_same_text(r[1]), -r[1], not r[2], -r[0]))
    scored = scored[:limit]
    groups = await _group_ids(session, [r[0] for r in scored])
    items = [
        TextSearchHit(
            post_id=post_id,
            jaccard=jac,
            same_text=sim.is_same_text(jac),
            contains=contains,
            snippet=_snippet(text_norm, query_norm),
            group_id=groups.get(post_id),
        )
        for post_id, jac, contains, text_norm in scored
    ]
    return TextSearchOut(query_norm=query_norm, items=items)
