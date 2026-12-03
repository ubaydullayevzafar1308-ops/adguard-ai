"""Сквозная проверка конвейера на синтетике (раздел 11 ТЗ, ворота волны B; раздел 9 — 3 сети + шум).

Все готовые модули работают вместе, как в ``worker-pipeline``: реестр — ``build_registry(strict=True)`` (все
``handlers.py`` в порядке ``core.modules.MODULE_ORDER``), события публикуют сами модули. Вручную **не**
публикуется ни ``ad.flagged.v1``, ни ``creative.grouped.v1``:

* сиды knowledge (опубликованный набор правил 7.4) и graph;
* ``make_synthetic.load(session)`` — каналы и страницы t.me/s через collector (``post.captured.v1``), заблокированные
  домены через graph;
* ``drain`` до опустошения outbox: smart_search группирует креативы → classificator считает сигналы и публикует
  ``ad.flagged.v1`` → graph расширяет сеть, ищет зеркала, публикует ``cluster.updated.v1``/``network.found.v1`` →
  classificator пересчитывает посты кластера.

Без сети: сайты синтетики (``sandbox/landings``) и песочница (контракт ``sandbox/README.md``) эмулируются respx.
Inference без весов: признаки картинок (PDQ/CLIP/OCR) детерминированно выдаются по ``manifest.images`` (варианты
одного креатива — близкие PDQ/CLIP, OCR баннера — текст из manifest с bbox); MinHash — настоящий (datasketch).
Тот же прогон с настоящими моделями — ``test_pipeline_synthetic_real_models`` (маркер ``ml``).
"""

from __future__ import annotations

import base64
import importlib.util
import json
import random
import re
import sys
import zlib
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType
from typing import Any
from urllib.parse import urlsplit

import httpx
import pytest
import respx
from sqlalchemy import text

from kuzatuv.core.blob import sha256_hex
from kuzatuv.core.ports import ModelInfo, OcrWord

ROOT = Path(__file__).resolve().parents[2]
SYNTHETIC_OUT = ROOT / "data" / "synthetic" / "out"
MANIFEST = SYNTHETIC_OUT / "manifest.json"
LANDINGS = ROOT / "sandbox" / "landings"
GENERATOR = ROOT / "data" / "synthetic" / "make_synthetic.py"
SANDBOX_URL = "http://sandbox.test:8100"

pytestmark = [
    pytest.mark.integration,
    pytest.mark.usefixtures("blob_store"),
    pytest.mark.skipif(
        not MANIFEST.exists(), reason="нет data/synthetic/out (python data/synthetic/make_synthetic.py)"
    ),
]


# --------------------------------------------------------------------------------------------- синтетика


@pytest.fixture(scope="module")
def manifest() -> dict[str, Any]:
    return json.loads(MANIFEST.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def synth() -> ModuleType:
    name = "kuzatuv_make_synthetic_integration_tests"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, GENERATOR)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


# ------------------------------------------------------------------------------- сайты и песочница (respx)


def _png(seed: str) -> bytes:
    """Маленький валидный PNG 1×1 (скриншот песочницы), разный для разных seed."""
    color = zlib.crc32(seed.encode()) & 0xFFFFFF

    def chunk(tag: bytes, data: bytes) -> bytes:
        return len(data).to_bytes(4, "big") + tag + data + (zlib.crc32(tag + data) & 0xFFFFFFFF).to_bytes(4, "big")

    ihdr = (1).to_bytes(4, "big") + (1).to_bytes(4, "big") + bytes([8, 2, 0, 0, 0])
    idat = zlib.compress(b"\x00" + color.to_bytes(3, "big"))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


class SyntheticWeb:
    """Лендинги синтетики по ``manifest.landings`` (+ дополнительные из теста) и эмулятор ``POST /render``."""

    def __init__(self, manifest: dict[str, Any]) -> None:
        self.landings: dict[str, dict[str, Any]] = {self._key(lp["url"]): lp for lp in manifest["landings"]}
        self.http_calls: list[str] = []
        self.sandbox_calls: list[str] = []

    @staticmethod
    def _key(url: str) -> str:
        parts = urlsplit(url)
        path = parts.path or "/"
        if not path.endswith("/"):
            path += "/"
        return f"{parts.hostname}{path}"

    def add(
        self, url: str, html: str, *, meta_refresh_to: str | None = None, js_redirect_to: str | None = None
    ) -> None:
        self.landings[self._key(url)] = {
            "url": url,
            "html": html,
            "meta_refresh_to": meta_refresh_to,
            "js_redirect_to": js_redirect_to,
        }

    def _landing(self, url: str) -> dict[str, Any] | None:
        return self.landings.get(self._key(url))

    def _html(self, url: str) -> str | None:
        lp = self._landing(url)
        if lp is None:
            return None
        if "html" in lp:
            return lp["html"]
        return (LANDINGS / lp["file"]).read_text(encoding="utf-8")

    def http_get(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        self.http_calls.append(url)
        body = self._html(url)
        if body is None:
            return httpx.Response(404, text="Not found", headers={"content-type": "text/html"})
        return httpx.Response(200, text=body, headers={"content-type": "text/html; charset=utf-8"})

    def render(self, request: httpx.Request) -> httpx.Response:
        url = json.loads(request.content)["url"]
        self.sandbox_calls.append(url)
        chain, current = [url], url
        for _ in range(5):
            lp = self._landing(current)
            if lp is None:
                return httpx.Response(502, json={"detail": "Страницу не удалось открыть"})
            nxt = lp.get("js_redirect_to") or lp.get("meta_refresh_to")
            if not nxt:
                break
            current = nxt
            chain.append(current)
        return httpx.Response(
            200,
            json={
                "url": url,
                "final_url": current,
                "status": 200,
                "title": "",
                "html": self._html(current) or "",
                "html_truncated": False,
                "screenshot_png_b64": base64.b64encode(_png(current)).decode(),
                "redirect_chain": chain,
                "blocked": [],
                "downloads_blocked": [],
                "elapsed_ms": 10,
            },
        )


@pytest.fixture
def web(manifest: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> Iterator[SyntheticWeb]:
    from kuzatuv.graph import resolver

    async def not_private(host: str) -> bool:  # SSRF-проверка graph без настоящего DNS
        return False

    monkeypatch.setattr(resolver, "resolves_to_private", not_private)
    site = SyntheticWeb(manifest)
    with respx.mock(assert_all_called=False) as router:
        router.post(f"{SANDBOX_URL}/render").mock(side_effect=site.render)
        router.get(url__regex=r"^https?://[^/]+\.example(/.*)?$").mock(side_effect=site.http_get)
        yield site


# ----------------------------------------------------------------------------------- inference без весов


def _unit(vec: list[float]) -> list[float]:
    norm = sum(x * x for x in vec) ** 0.5
    return [x / norm for x in vec]


def _vector(seed: int) -> list[float]:
    rnd = random.Random(seed)
    return _unit([rnd.gauss(0, 1) for _ in range(512)])


def _bits(seed: int) -> str:
    rnd = random.Random(seed)
    return "".join(rnd.choice("01") for _ in range(256))


class _Pdq(tuple):
    """Как ``inference.PdqResult``: ``(bits, quality)`` + model/version."""

    def __new__(cls, bits: str, quality: int):  # type: ignore[no-untyped-def]
        obj = super().__new__(cls, (bits, quality))
        obj.model = "manifest-pdq"
        obj.version = "test"
        return obj


class _Vec(list):
    model = "manifest-clip"
    version = "test"


class ManifestInference:
    """PDQ/CLIP/OCR по sha256 картинки из ``manifest.images``: варианты одного креатива близки, разные — нет."""

    def __init__(self, manifest: dict[str, Any]) -> None:
        self.features: dict[str, tuple[str, list[float], str]] = {}
        bases: dict[str, int] = {}
        for i, (name, meta) in enumerate(sorted(manifest["images"].items())):
            group = (meta.get("creative") or name) if meta.get("variant") else name
            seed = bases.setdefault(group, 1000 + len(bases))
            bits, vec = _bits(seed), _vector(seed)
            if meta.get("variant") not in (None, "original"):
                rnd = random.Random(i)
                flip = set(rnd.sample(range(256), 16))
                bits = "".join(("1" if b == "0" else "0") if j in flip else b for j, b in enumerate(bits))
                vec = _unit([0.9 * a + 0.1 * b for a, b in zip(vec, _vector(5000 + i), strict=True)])
            self.features[meta["sha256"]] = (bits, vec, meta.get("ocr_text", ""))
        self.calls = {"ocr": 0, "pdq": 0, "clip": 0}

    def _spec(self, data: bytes) -> tuple[str, list[float], str]:
        spec = self.features.get(sha256_hex(bytes(data)))
        if spec is None:
            raise ValueError("cannot identify image file")
        return spec

    def pdq(self, data: bytes) -> _Pdq:
        self.calls["pdq"] += 1
        return _Pdq(self._spec(data)[0], 90)

    def pdq_variants(self, data: bytes) -> list[_Pdq]:
        return [self.pdq(data)]

    def clip(self, data: bytes) -> _Vec:
        return self.clip_batch([data])[0]

    def clip_batch(self, images: list[bytes]) -> list[_Vec]:
        self.calls["clip"] += 1
        return [_Vec(self._spec(d)[1]) for d in images]

    def ocr(self, data: bytes) -> list[OcrWord]:
        self.calls["ocr"] += 1
        words = self._spec(data)[2].split()
        return [OcrWord(w, 0.95, (10 + 60 * i, 10, 60 + 60 * i, 40)) for i, w in enumerate(words)]

    def model_info(self) -> dict[str, ModelInfo]:
        return {k: ModelInfo(f"manifest-{k}", "test") for k in ("ocr", "pdq", "clip", "minhash")}

    def available(self) -> dict[str, bool]:
        return {"ocr": True, "pdq": True, "clip": True, "minhash": True}


@pytest.fixture
def manifest_inference(manifest: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> ManifestInference:
    import kuzatuv.inference.service as inference

    fake = ManifestInference(manifest)
    for name in ("pdq", "pdq_variants", "clip", "clip_batch", "ocr", "model_info", "available"):
        monkeypatch.setattr(inference, name, getattr(fake, name))
    return fake


# ------------------------------------------------------------------------------------------------ прогон


def _registry():  # type: ignore[no-untyped-def]
    from kuzatuv.workers.pipeline import build_registry

    return build_registry(strict=True)


async def _seed(sessionmaker) -> None:  # type: ignore[no-untyped-def]
    """Сиды, без которых конвейер не работает: набор правил (knowledge) и справочники graph."""
    from kuzatuv.graph import seed as graph_seed
    from kuzatuv.knowledge import seed as knowledge_seed

    for module in (knowledge_seed, graph_seed):
        async with sessionmaker() as s:
            await module.seed(s)
            await s.commit()


async def _drain(run_outbox) -> Any:  # type: ignore[no-untyped-def]
    result = await run_outbox(registry=_registry())
    assert result.failed == 0, result
    assert result.dead == 0, result
    return result


async def _counts(sessionmaker) -> dict[str, int]:  # type: ignore[no-untyped-def]
    queries = {
        "signals": "SELECT count(*) FROM classificator.signals",
        "clusters": "SELECT count(*) FROM graph.clusters",
        "cluster_members": "SELECT count(*) FROM graph.cluster_members",
        "edges": "SELECT count(*) FROM graph.edges",
        "requests": "SELECT count(*) FROM graph.requests",
        "creative_groups": "SELECT count(*) FROM smart_search.creative_groups",
        "events": "SELECT count(*) FROM core.outbox",
        "posts": "SELECT count(*) FROM collector.posts",
        "pending": "SELECT count(*) FROM core.outbox WHERE processed_at IS NULL",
    }
    async with sessionmaker() as s:
        return {k: int((await s.execute(text(q))).scalar_one()) for k, q in queries.items()}


async def _post_ids(sessionmaker, manifest: dict[str, Any]) -> dict[str, int]:  # type: ignore[no-untyped-def]
    async with sessionmaker() as s:
        rows = (
            await s.execute(
                text(
                    "SELECT c.username, p.message_id, p.id FROM collector.posts p "
                    "JOIN collector.channels c ON c.id = p.channel_id"
                )
            )
        ).all()
    by_key = {f"{u}/{m}": pid for u, m, pid in rows}
    return {p["key"]: by_key[f"{p['username']}/{p['message_id']}"] for p in manifest["posts"]}


async def _run_pipeline(sessionmaker, run_outbox, synth, manifest) -> dict[str, int]:  # type: ignore[no-untyped-def]
    await _seed(sessionmaker)
    await _drain(run_outbox)  # rules.published.v1 и события сидов
    async with sessionmaker() as s:
        report = await synth.load(s)
        await s.commit()
    assert report["channels"] == len(manifest["channels"])
    await _drain(run_outbox)
    return await _post_ids(sessionmaker, manifest)


async def _check_pipeline(sessionmaker, run_outbox, synth, manifest, web, post_ids) -> None:  # type: ignore[no-untyped-def]
    from kuzatuv.classificator import service as classificator
    from kuzatuv.graph import service as graph
    from kuzatuv.smart_search import service as smart_search

    counts = await _counts(sessionmaker)
    assert counts["pending"] == 0, "outbox не опустошён"
    assert counts["posts"] == len(manifest["posts"])

    async with sessionmaker() as s:
        # события публикуют сами модули: creative.grouped.v1 — smart_search, ad.flagged.v1 — classificator
        by_type = dict(
            (await s.execute(text("SELECT type, array_agg(DISTINCT source) FROM core.outbox GROUP BY type"))).all()
        )
        assert by_type.get("creative.grouped.v1") == ["kuzatuv/smart_search"], by_type
        assert by_type.get("ad.flagged.v1") == ["kuzatuv/classificator"], by_type
        assert by_type.get("network.found.v1") == ["kuzatuv/graph"], by_type
        assert "cluster.updated.v1" in by_type and "post.captured.v1" in by_type
        failed = (await s.execute(text("SELECT count(*) FROM core.outbox WHERE attempts > 0"))).scalar_one()
        assert failed == 0, "есть события, обработанные с ошибкой"

        # ровно 3 кластера = 3 сети из manifest; шумовые каналы не в кластерах
        clusters = await graph.list_clusters(s)
        expected = {frozenset(c["channels"]): c for c in manifest["expected_clusters"]}
        assert len(clusters) == manifest["expected_cluster_count"] == 3
        assert {frozenset(c.channels) for c in clusters} == set(expected)
        noise = set(manifest["noise_channels"])
        assert not any(noise & set(c.channels) for c in clusters)

        # зеркало: luckyspin-win.example — общий трекер Метрики с заблокированным luckyspin.example
        assert await graph.domain_status(s, "luckyspin-win.example") == "mirror"
        assert await graph.is_blocked_or_mirror(s, "luckyspin-win.example")
        mirror = await graph.get_domain(s, "luckyspin-win.example")
        assert mirror is not None and mirror.mirror_of == "luckyspin.example"

        # в каждой сети есть красный сигнал classificator; роль по гипотезе — как в manifest
        for summary in clusters:
            exp = expected[frozenset(summary.channels)]
            detail = await graph.get_cluster(s, summary.id)
            assert detail is not None and detail.has_red
            assert detail.confidence >= exp["min_pair_confidence"] - 1e-9
            assert detail.top_hypothesis == exp["expected_role"]
            statuses = []
            for pid in detail.post_ids:
                signal = await classificator.get_latest_signal(s, pid)
                statuses.append(signal.status if signal else None)
            assert "red" in statuses, f"сеть {exp['network']}: нет красного сигнала ({statuses})"

        # smart_search: креативы сети — одна группа, шум не группируется с рекламой
        networks = {ch["username"]: ch.get("network") for ch in manifest["channels"]}
        groups = await smart_search.list_creative_groups(s)
        assert groups
        posts = {p["key"]: p for p in manifest["posts"]}
        key_by_id = {v: k for k, v in post_ids.items()}
        for g in groups:
            nets = {networks.get(posts[key_by_id[pid]]["username"]) for pid in g.post_ids if pid in key_by_id}
            assert None not in nets, f"шумовой канал в группе креативов {g.id}"

        # приёмка 7.4 на синтетике (сценарии manifest, кроме tz74_a — ему нужно подтверждённое дело)
        scen = manifest["scenarios"]
        b = await classificator.get_latest_signal(s, post_ids["tz74_b"])
        assert (b.score, b.status) == (scen["tz74_b"]["score"], "green") and b.feature_codes == ["no_reklama_mark"]
        c = await classificator.get_latest_signal(s, post_ids["tz74_c"])
        assert set(scen["tz74_c"]["features_include"]) <= set(c.feature_codes) and c.status in ("yellow", "red")
        ocr = await classificator.get_latest_signal(s, post_ids["ocr_banner"])
        forbidden = ocr.feature("forbidden_topic")
        assert forbidden is not None and forbidden.source == "ocr" and forbidden.bbox
        promise = await classificator.get_latest_signal(s, post_ids[scen["promise"]["post"]])
        assert "promise" in promise.feature_codes
        supplement = await classificator.get_latest_signal(s, post_ids[scen["supplement_discount"]["post"]])
        assert "supplement_discount" in supplement.feature_codes
        legal = await classificator.get_latest_signal(s, post_ids[scen["legal_ad_marked"]["post"]])
        assert legal.status == "green"
        # заблокированный домен в ссылке → blocked_domain (уже на post.captured.v1: graph раньше classificator)
        a = await classificator.get_latest_signal(s, post_ids["A-w1-syn_kino_tv"])
        assert a.status == "red" and "blocked_domain" in a.feature_codes

        # телефонов в открытом виде нет в событиях (998XXXXXXXXX вне hex-хешей)
        payloads = (await s.execute(text("SELECT data::text FROM core.outbox"))).scalars().all()
        leaked = [p for p in payloads if re.search(r"(?<![0-9a-f])\+?998\d{9}(?![0-9a-f])", p)]
        assert not leaked, leaked[:3]

    # лендинги проверены через эмуляцию: JS-редирект go.fastprofit → песочница
    assert any("go.fastprofit.example" in u for u in web.sandbox_calls)

    # повторный прогон (load + drain) и повторная доставка не добавляют сигналов, кластеров и событий
    async with sessionmaker() as s:
        await synth.load(s)
        await s.commit()
    await _drain(run_outbox)
    again = await _counts(sessionmaker)
    for key in ("signals", "clusters", "cluster_members", "edges", "requests", "creative_groups", "events", "posts"):
        assert again[key] == counts[key], (key, counts[key], again[key])

    async with sessionmaker() as s:
        await s.execute(text("UPDATE core.outbox SET processed_at = NULL"))
        await s.commit()
    await _drain(run_outbox)
    redelivered = await _counts(sessionmaker)
    for key in ("signals", "clusters", "cluster_members", "edges", "requests", "creative_groups", "events", "posts"):
        assert redelivered[key] == counts[key], (key, counts[key], redelivered[key])


async def test_pipeline_synthetic_all_modules(
    sessionmaker, run_outbox, synth, manifest, web, manifest_inference
) -> None:  # type: ignore[no-untyped-def]
    post_ids = await _run_pipeline(sessionmaker, run_outbox, synth, manifest)
    assert manifest_inference.calls["clip"] and manifest_inference.calls["ocr"]
    await _check_pipeline(sessionmaker, run_outbox, synth, manifest, web, post_ids)


@pytest.mark.ml
async def test_pipeline_synthetic_real_models(sessionmaker, run_outbox, synth, manifest, web) -> None:  # type: ignore[no-untyped-def]
    """Тот же прогон с настоящими моделями inference (PDQ, CLIP, OCR) — нужен extra ``ml``/``ocr`` и веса."""
    for module in ("torch", "open_clip", "pdqhash"):
        pytest.importorskip(module)
    from kuzatuv.inference import service as inference

    missing = [k for k, ok in inference.available().items() if not ok]
    if missing:
        pytest.skip(f"inference недоступен: {missing}")
    post_ids = await _run_pipeline(sessionmaker, run_outbox, synth, manifest)
    await _check_pipeline(sessionmaker, run_outbox, synth, manifest, web, post_ids)


# ---------------------------------------------------------------- редирект на заблокированный домен


async def test_redirect_to_blocked_domain_flagged_on_capture(
    sessionmaker, run_outbox, synth, manifest, web, manifest_inference
) -> None:  # type: ignore[no-untyped-def]
    """Ссылка поста ведёт через meta refresh на заблокированный домен → ``blocked_domain`` уже в сигнале,
    посчитанном на ``post.captured.v1`` (graph записывает конечный домен раньше, чем classificator считает)."""
    from kuzatuv.classificator import service as classificator
    from kuzatuv.collector import service as collector
    from kuzatuv.graph import service as graph

    await _seed(sessionmaker)
    async with sessionmaker() as s:
        report = await graph.import_blocked_domains(s, [dict(r) for r in manifest["blocked_domains"]])
        await s.commit()
    assert report.accepted == 1
    await _drain(run_outbox)

    redirect = "https://go.spin-redirect.example/"
    web.add(
        redirect,
        '<html><head><meta http-equiv="refresh" content="0; url=https://luckyspin.example/"></head><body></body></html>',
        meta_refresh_to="https://luckyspin.example/",
    )
    channel = synth.Channel("syn_redirect_probe", "Redirect probe (syn)", 1200, "noise")
    post = synth.Post(
        key="redirect-probe",
        username="syn_redirect_probe",
        message_id=77,
        published_at=datetime(2026, 12, 1, 9, 0, tzinfo=UTC),
        text=f"Yangi o'yin, ro'yxatdan o'ting: {redirect}",
        kind="scenario",
        links=[redirect],
        views=500,
    )
    page = synth.render_channel_page(channel, [post], {})
    async with sessionmaker() as s:
        await collector.add_channel(s, "syn_redirect_probe", "seed", "hot", title=channel.title, enabled=False)
        await collector.ingest_page_html(s, "syn_redirect_probe", page, datetime.now(UTC) + timedelta(minutes=1))
        await s.commit()
    await _drain(run_outbox)

    async with sessionmaker() as s:
        pid = (
            await s.execute(
                text(
                    "SELECT p.id FROM collector.posts p JOIN collector.channels c ON c.id = p.channel_id "
                    "WHERE c.username = 'syn_redirect_probe' AND p.message_id = 77"
                )
            )
        ).scalar_one()
        evidence = await graph.get_post_evidence(s, pid)
        assert "luckyspin.example" in evidence.domains
        first = (
            await s.execute(
                text("SELECT id, reason FROM classificator.signals WHERE post_id = :p ORDER BY id LIMIT 1"),
                {"p": pid},
            )
        ).one()
        assert first.reason == "post.captured.v1"
        signal = await classificator.get_signal(s, first.id)
    feature = signal.feature("blocked_domain")
    assert feature is not None, signal.feature_codes
    assert feature.fragment == "luckyspin.example"
    assert any("go.spin-redirect.example" in u for u in web.http_calls + web.sandbox_calls)


# ------------------------------------------------------------------------------------------- make demo


async def test_make_demo_runs_pipeline(sessionmaker, manifest, web, manifest_inference, capsys) -> None:  # type: ignore[no-untyped-def]
    """``kuzatuv.demo.run_demo()`` (``make demo``): сиды → синтетика → конвейер всех модулей без ошибок → 3 сети."""
    from kuzatuv import demo
    from kuzatuv.graph import service as graph

    await demo.run_demo()
    out = capsys.readouterr().out
    assert "с ошибкой 0, пропущено 0" in out, out
    counts = await _counts(sessionmaker)
    assert counts["pending"] == 0
    async with sessionmaker() as s:
        clusters = await graph.list_clusters(s)
    assert {frozenset(c.channels) for c in clusters} == {
        frozenset(c["channels"]) for c in manifest["expected_clusters"]
    }
