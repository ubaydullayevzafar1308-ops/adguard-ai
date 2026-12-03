"""service graph на БД с подменёнными соседями (collector/classificator — через их service, здесь фейки)."""

from __future__ import annotations

import csv
import io
import re
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
import respx
from openpyxl import load_workbook
from sqlalchemy import func, select, text

from kuzatuv.core.events import CLUSTER_UPDATED, DOMAIN_STATUS_CHANGED, NETWORK_FOUND, SOURCE_DISCOVERED, OutboxEvent
from kuzatuv.core.security import hash_phone
from kuzatuv.graph import service
from kuzatuv.graph.models import Cluster, Domain, Edge, Node, Request

pytestmark = pytest.mark.usefixtures("blob_store")
#: настоящий _ocr_text (autouse-фикстура conftest подменяет его заглушкой)
ORIGINAL_OCR_TEXT = service._ocr_text
T0 = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)
SANDBOX = "http://sandbox.test:8100"


class FakeCollector:
    def __init__(self) -> None:
        self.posts: dict[int, SimpleNamespace] = {}
        self.channels: set[str] = set()

    def add(self, post_id: int, username: str, text: str = "", links=(), mentions=(), media=(), minutes=0):  # type: ignore[no-untyped-def]
        self.channels.add(username)
        self.posts[post_id] = SimpleNamespace(
            id=post_id,
            username=username,
            text_raw=text,
            links=list(links),
            mentions=list(mentions),
            media=list(media),
            published_at=T0 + timedelta(minutes=minutes),
            first_seen_at=T0,
            is_stub=False,
        )

    async def get_post(self, session, post_id):  # type: ignore[no-untyped-def]
        return self.posts.get(post_id)

    async def get_posts(self, session, ids):  # type: ignore[no-untyped-def]
        return [self.posts[i] for i in ids if i in self.posts]

    async def get_channel_by_username(self, session, username):  # type: ignore[no-untyped-def]
        return SimpleNamespace(username=username) if username in self.channels else None


class FakeClassificator:
    def __init__(self) -> None:
        self.red: set[int] = set()

    async def get_latest_signal(self, session, post_id):  # type: ignore[no-untyped-def]
        return SimpleNamespace(status="red" if post_id in self.red else "green")


@pytest.fixture
def neighbors(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    fakes = SimpleNamespace(collector=FakeCollector(), classificator=FakeClassificator())

    def neighbor(module: str) -> Any:
        return getattr(fakes, module, None)

    monkeypatch.setattr(service, "_neighbor", neighbor)
    return fakes


async def _events(session, type_: str) -> list[OutboxEvent]:  # type: ignore[no-untyped-def]
    return list((await session.execute(select(OutboxEvent).where(OutboxEvent.type == type_))).scalars())


def _network_post(
    fc: FakeCollector, pid: int, channel: str, *, promo: str, bot: str, phone: str, minutes: int = 0
) -> None:
    fc.add(pid, channel, f"Super bonus! promokod: {promo}\nBot: @{bot}\nTel: {phone}", minutes=minutes)


# --------------------------------------------------------------------------- накопление улик


async def test_ingest_post_creates_nodes_edges_idempotent(db_session, neighbors) -> None:  # type: ignore[no-untyped-def]
    fc = neighbors.collector
    fc.add(
        1,
        "chan_one",
        "promokod: LUCKY777 @Lucky_BOT Tel: +998 90 123-45-67 https://t.me/other_chan",
        mentions=["other_chan", "lucky_bot"],
    )
    ev = await service.ingest_post(db_session, 1, resolve=False)
    assert ev is not None
    assert ev.bots == ["lucky_bot"] and ev.promos == ["LUCKY777"]
    assert ev.phone_hashes == [hash_phone("+998901234567")]
    assert ev.phone_masks == ["+998 90 ***-**-67"]
    assert ev.mentions == ["other_chan"]
    edges = (await db_session.execute(select(func.count()).select_from(Edge))).scalar()
    await service.ingest_post(db_session, 1, resolve=False)
    assert (await db_session.execute(select(func.count()).select_from(Edge))).scalar() == edges  # повтор — без дублей
    types = set((await db_session.execute(select(Node.type))).scalars())
    assert types <= {"channel", "bot", "promo", "phone_hash"}
    # сырого телефона нет в узлах
    values = " ".join((await db_session.execute(select(Node.value))).scalars())
    labels = " ".join(filter(None, (await db_session.execute(select(Node.label))).scalars()))
    assert "1234567" not in values + labels


async def test_ingest_post_ocr_text_evidence(db_session, neighbors, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """7.5-03: улики из OCR-текста картинки (промокод/бот на баннере)."""

    async def fake_ocr(media: Any) -> str:
        return "BONUS 200% PROMOKOD: BANNER2026 @banner_spin_bot" if media else ""

    monkeypatch.setattr(service, "_ocr_text", fake_ocr)
    neighbors.collector.add(5, "chan_ocr", "Omadingizni sinab ko'ring!", media=["a" * 64])
    ev = await service.ingest_post(db_session, 5, resolve=False)
    assert ev is not None and ev.promos == ["BANNER2026"] and ev.bots == ["banner_spin_bot"]


async def test_ocr_text_uses_inference_and_blob(db_session, blob_store, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """_ocr_text: картинка из BlobStore → inference.ocr → текст (без настоящей модели)."""
    sha = await blob_store.put(b"\xff\xd8 fake jpeg", "image/jpeg")
    word = SimpleNamespace(text="PROMOKOD:")
    fake_inference = SimpleNamespace(
        ocr=lambda data: [word, SimpleNamespace(text="OCR12345")], ocr_text=lambda ws: " ".join(w.text for w in ws)
    )
    monkeypatch.setattr(service, "_neighbor", lambda m: fake_inference if m == "inference" else None)
    monkeypatch.setattr(service, "OCR_ENABLED", True)
    assert await ORIGINAL_OCR_TEXT([sha]) == "PROMOKOD: OCR12345"
    monkeypatch.setattr(service, "OCR_ENABLED", False)
    assert await ORIGINAL_OCR_TEXT([sha]) == ""


@respx.mock
async def test_ingest_links_redirects_trackers_domains(db_session, neighbors) -> None:  # type: ignore[no-untyped-def]
    respx.get("https://short.example/x").mock(
        return_value=httpx.Response(301, headers={"Location": "https://brand.example/"})
    )
    page = "<html><body>" + "Brand matn " * 10 + "<script>ym(12345678, 'init', {})</script></body></html>"
    respx.get("https://brand.example/").mock(
        return_value=httpx.Response(200, text=page, headers={"content-type": "text/html"})
    )
    neighbors.collector.add(
        7, "chan_links", "Sotib oling", links=["https://short.example/x", "https://t.me/brand_shop_bot"]
    )
    ev = await service.ingest_post(db_session, 7)
    assert ev is not None
    assert ev.domains == ["short.example", "brand.example"] and ev.final_domains == ["brand.example"]
    assert ev.trackers == ["metrika:12345678"] and ev.bots == ["brand_shop_bot"]
    brand = await db_session.get(Domain, "brand.example")
    assert brand.redirect_chain == ["https://short.example/x", "https://brand.example/"]
    assert brand.trackers == ["metrika:12345678"] and brand.last_checked_at is not None
    redirect = (await db_session.execute(select(Edge).where(Edge.evidence == "redirect"))).scalars().all()
    assert len(redirect) == 1
    # повтор поста — из кэша link_resolutions, без новых запросов
    calls = respx.calls.call_count
    neighbors.collector.add(8, "chan_links2", "", links=["https://short.example/x"])
    await service.ingest_post(db_session, 8)
    assert respx.calls.call_count == calls


@respx.mock
async def test_sites_source_off_makes_no_requests(db_session, neighbors, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    async def off(session, code):  # type: ignore[no-untyped-def]
        return code != "sites"

    monkeypatch.setattr(neighbors.collector, "is_source_enabled", off, raising=False)
    neighbors.collector.add(9, "chan_off", "Sotib oling", links=["https://brand.example/"])
    await service.ingest_post(db_session, 9)
    assert respx.calls.call_count == 0


@respx.mock
async def test_sandbox_screenshot_saved_to_blob(db_session, neighbors, blob_store) -> None:  # type: ignore[no-untyped-def]
    """7.5-19/26: JS-редирект → песочница; скриншот в BlobStore, sha256 в domains.screenshot_sha256."""
    import base64

    respx.get("https://go.example/").mock(
        return_value=httpx.Response(200, text="<script>location.href='https://land.example/'</script>")
    )
    png = b"\x89PNG\r\n\x1a\n-screenshot"
    respx.post(f"{SANDBOX}/render").mock(
        return_value=httpx.Response(
            200,
            json={
                "url": "https://go.example/",
                "final_url": "https://land.example/",
                "status": 200,
                "html": "<html>G-LANDAB1234</html>",
                "screenshot_png_b64": base64.b64encode(png).decode(),
                "redirect_chain": ["https://go.example/", "https://land.example/"],
            },
        )
    )
    neighbors.collector.add(9, "chan_js", "", links=["https://go.example/"])
    await service.ingest_post(db_session, 9)
    land = await db_session.get(Domain, "land.example")
    assert land.screenshot_sha256 and await blob_store.get(land.screenshot_sha256) == png
    assert land.trackers == ["ga:G-LANDAB1234"]


# --------------------------------------------------------------------------- домены, зеркала, импорт


async def test_import_blocked_domains_report_and_events(db_session, neighbors) -> None:  # type: ignore[no-untyped-def]
    report = await service.import_blocked_domains(
        db_session,
        [
            {"domain": "Bad.Example", "reason": "казино", "blocked_at": "2026-11-15", "source": "committee"},
            "https://www.casino-two.example/path",
            {"domain": ""},
            "not a domain",
            "bad.example",
        ],
    )
    assert report.total == 5 and report.accepted == 2 and report.created == 2
    assert [r.reason for r in report.rejected] == ["Пустой домен", "Некорректный домен", "Повтор домена в файле"]
    row = await db_session.get(Domain, "bad.example")
    assert row.status == "blocked" and row.reason == "казино" and str(row.blocked_at) == "2026-11-15"
    events = await _events(db_session, DOMAIN_STATUS_CHANGED)
    assert {(e.data["domain"], e.data["old_status"], e.data["new_status"]) for e in events} == {
        ("bad.example", None, "blocked"),
        ("casino-two.example", None, "blocked"),
    }
    again = await service.import_blocked_domains(db_session, ["bad.example"])
    assert again.unchanged == 1 and again.created == 0
    assert len(await _events(db_session, DOMAIN_STATUS_CHANGED)) == 2
    assert [d.domain for d in await service.list_domains(db_session, "blocked")] == [
        "bad.example",
        "casino-two.example",
    ]


async def test_mirror_by_shared_tracker_event(db_session) -> None:  # type: ignore[no-untyped-def]
    """Приёмка 7.5: домен с трекером заблокированного помечен mirror (+ domain.status_changed.v1)."""
    await service.import_blocked_domains(db_session, ["blocked.example"])
    db_session.add_all(
        [
            Domain(domain="mirror.example", status="new", trackers=["metrika:777777", "ga:G-OTHER1234"]),
            Domain(domain="other.example", status="new", trackers=["ga:G-UNRELATED"]),
        ]
    )
    blocked = await db_session.get(Domain, "blocked.example")
    blocked.trackers = ["metrika:777777"]
    await db_session.flush()
    found = await service.refresh_mirrors(db_session)
    assert found == ["mirror.example"]
    mirror = await db_session.get(Domain, "mirror.example")
    assert mirror.status == "mirror" and mirror.mirror_of == "blocked.example"
    assert (await db_session.get(Domain, "other.example")).status == "new"
    assert await service.is_blocked_or_mirror(db_session, "MIRROR.example")
    assert await service.is_blocked_or_mirror(db_session, "blocked.example")
    assert not await service.is_blocked_or_mirror(db_session, "other.example")
    assert not await service.is_blocked_or_mirror(db_session, "unknown.example")
    assert await service.domain_status(db_session, "mirror.example") == "mirror"
    ev = [e.data for e in await _events(db_session, DOMAIN_STATUS_CHANGED) if e.data["domain"] == "mirror.example"]
    assert ev == [
        {"domain": "mirror.example", "old_status": "new", "new_status": "mirror", "mirror_of": "blocked.example"}
    ]
    assert await service.refresh_mirrors(db_session) == []  # повтор — без событий


@respx.mock
async def test_blocked_but_active(db_session, neighbors) -> None:  # type: ignore[no-untyped-def]
    """7.5-112: заблокированный домен, который при проверке отвечает → blocked_but_active."""
    await service.import_blocked_domains(db_session, ["casino.example"])
    respx.get("https://casino.example/").mock(
        return_value=httpx.Response(
            200, text="<html>" + "Kazino " * 20 + "</html>", headers={"content-type": "text/html"}
        )
    )
    neighbors.collector.add(11, "chan_b", "", links=["https://casino.example/"])
    await service.ingest_post(db_session, 11)
    assert await service.domain_status(db_session, "casino.example") == "blocked_but_active"
    assert await service.is_blocked_or_mirror(db_session, "casino.example")


async def test_channels_count_for_entity(db_session, neighbors) -> None:  # type: ignore[no-untyped-def]
    fc = neighbors.collector
    for pid, ch in enumerate(("c_aaaa", "c_bbbb", "c_cccc"), start=1):
        _network_post(fc, pid, ch, promo="SHARED3", bot="shared_x_bot", phone="+998 90 000-00-01")
    _network_post(fc, 4, "c_aaaa", promo="SHARED3", bot="only_one_bot", phone="+998 90 000-00-02")
    for pid in range(1, 5):
        await service.ingest_post(db_session, pid, resolve=False)
    assert await service.channels_count_for_entity(db_session, "promo", "SHARED3") == 3
    assert await service.channels_count_for_entity(db_session, "bot", "@Shared_X_Bot") == 3
    assert await service.channels_count_for_entity(db_session, "bot", "only_one_bot") == 1
    assert await service.channels_count_for_entity(db_session, "phone", "+998900000001") == 3
    assert await service.channels_count_for_entity(db_session, "promo", "NOPE1") == 0
    with pytest.raises(ValueError):
        await service.channels_count_for_entity(db_session, "person", "x")


# --------------------------------------------------------------------------- кластеризация, события


async def _two_networks(db_session, fc: FakeCollector) -> None:  # type: ignore[no-untyped-def]
    for i, ch in enumerate(("net_a_one", "net_a_two", "net_a_three")):
        _network_post(fc, 100 + i, ch, promo="AAAA1", bot="net_a_bot", phone="+998 90 000-00-11", minutes=i)
    for i, ch in enumerate(("net_b_one", "net_b_two")):
        # у сети B боты разные: общие только промокод и телефон (0.7)
        _network_post(fc, 200 + i, ch, promo="BBBB2", bot=f"net_b{i}_bot", phone="+998 90 000-00-22", minutes=i)
    fc.add(300, "noise_one", "Ob-havo: ertaga yomg'ir. Tel: +998 90 000-00-33")
    for pid in fc.posts:
        await service.ingest_post(db_session, pid, resolve=False)


async def test_post_captured_only_accumulates(db_session, neighbors) -> None:  # type: ignore[no-untyped-def]
    await _two_networks(db_session, neighbors.collector)
    assert (await db_session.execute(select(func.count()).select_from(Cluster))).scalar() == 0
    assert await _events(db_session, CLUSTER_UPDATED) == []


async def test_expand_and_cluster_from_seed(db_session, neighbors) -> None:  # type: ignore[no-untyped-def]
    await _two_networks(db_session, neighbors.collector)
    cid = await service.expand_and_cluster(db_session, 100, red_post_ids={100})
    assert cid is not None
    detail = await service.get_cluster(db_session, cid)
    assert set(detail.channels) == {"net_a_one", "net_a_two", "net_a_three"}
    # промокод + бот + телефон = 1 − 0.5·0.5·0.6
    assert detail.confidence == pytest.approx(1 - 0.5 * 0.5 * 0.6)
    assert detail.has_red
    updated = await _events(db_session, CLUSTER_UPDATED)
    assert [e.data["cluster_id"] for e in updated] == [cid]
    assert sorted(updated[0].data["post_ids"]) == [100, 101, 102]
    assert [e.data["cluster_id"] for e in await _events(db_session, NETWORK_FOUND)] == [cid]
    # затравка сети A не создаёт кластер сети B
    assert (await db_session.execute(select(func.count()).select_from(Cluster))).scalar() == 1
    # черновик запроса к Telegram по боту-назначению
    reqs = await service.list_requests(db_session, cluster_id=cid)
    assert [(r.addressee, r.target) for r in reqs] == [("telegram", "@net_a_bot")]
    assert "AAAA1" in reqs[0].draft_text and "+998 90 ***-**-11" in reqs[0].draft_text
    assert not re.search(r"998\d{9}|000-00-11", reqs[0].draft_text)
    # повтор затравки: кластер тот же, без новых событий
    assert await service.expand_and_cluster(db_session, 101, red_post_ids={101}) == cid
    assert len(await _events(db_session, CLUSTER_UPDATED)) == 1
    assert len(await _events(db_session, NETWORK_FOUND)) == 1


async def test_network_found_only_with_red_post(db_session, neighbors) -> None:  # type: ignore[no-untyped-def]
    """network.found.v1 — только для кластеров, где есть красный пост (и отрицательный случай)."""
    await _two_networks(db_session, neighbors.collector)
    cid = await service.expand_and_cluster(db_session, 200)  # красных нет
    assert cid is not None
    assert await _events(db_session, NETWORK_FOUND) == []
    assert not (await service.get_cluster(db_session, cid)).has_red
    neighbors.classificator.red.add(201)  # classificator пометил пост красным
    neighbors.collector.add(202, "net_b_one", "promokod: BBBB2 yana")
    await service.ingest_post(db_session, 202, resolve=False)
    assert await service.expand_and_cluster(db_session, 202) == cid
    found = await _events(db_session, NETWORK_FOUND)
    assert [e.data["cluster_id"] for e in found] == [cid]


async def test_rebuild_clusters_and_stable_ids(db_session, neighbors) -> None:  # type: ignore[no-untyped-def]
    await _two_networks(db_session, neighbors.collector)
    first = await service.expand_and_cluster(db_session, 100)
    ids = await service.rebuild_clusters(db_session)
    assert len(ids) == 2 and first in ids  # шумовой канал — не кластер
    clusters = await service.list_clusters(db_session)
    assert {frozenset(c.channels) for c in clusters} == {
        frozenset({"net_a_one", "net_a_two", "net_a_three"}),
        frozenset({"net_b_one", "net_b_two"}),
    }
    assert [c.id for c in await service.list_clusters(db_session, min_confidence=0.75)] == [first]
    assert len(await service.list_clusters(db_session, min_confidence=0.5)) == 2
    post_cluster = await service.get_cluster_for_post(db_session, 201)
    assert post_cluster is not None and set(post_cluster.channels) == {"net_b_one", "net_b_two"}
    assert await service.get_cluster_for_post(db_session, 300) is None


async def test_source_discovered_for_unknown_mentions(db_session, neighbors) -> None:  # type: ignore[no-untyped-def]
    fc = neighbors.collector
    for i, ch in enumerate(("disc_one", "disc_two")):
        fc.add(400 + i, ch, "promokod: DISC1 @disc_x_bot", mentions=["signals_chan", "disc_one", "disc_two"])
    for pid in (400, 401):
        await service.ingest_post(db_session, pid, resolve=False)
    await service.expand_and_cluster(db_session, 400, red_post_ids={400})
    events = await _events(db_session, SOURCE_DISCOVERED)
    assert [e.data for e in events] == [{"username": "signals_chan", "reason": "mention", "post_id": 400}]
    assert events[0].source == "kuzatuv/graph" and events[0].subject == "channel/signals_chan"
    await service.expand_and_cluster(db_session, 401, red_post_ids={401})
    assert len(await _events(db_session, SOURCE_DISCOVERED)) == 1  # не дублируем


async def test_creative_edge_and_owner(db_session, neighbors) -> None:  # type: ignore[no-untyped-def]
    fc = neighbors.collector
    fc.add(500, "cr_one", "@cr_shop_bot", minutes=0)
    fc.add(501, "cr_two", "@cr_shop_bot", minutes=5)
    for pid in (500, 501):
        await service.ingest_post(db_session, pid, resolve=False)
    assert await service.add_creative_edge(db_session, 500, 9, 0.95)
    assert await service.add_creative_edge(db_session, 501, 9, 91.0)  # проценты
    assert not await service.add_creative_edge(db_session, 501, 10, 0.80)  # < 88 — не креатив
    assert await service.add_creative_edge(db_session, 501, 11, 0.85, "text")  # MinHash ≥ 0.8
    assert not await service.add_creative_edge(db_session, 501, 12, 0.5, "text")
    ev = await service.get_post_evidence(db_session, 501)
    assert ev.creative_groups == ["9"] and ev.text_prints == ["11"]
    await service.set_destination_owner(db_session, "bot", "@cr_shop_bot", "OOO Cr Shop")
    cid = await service.expand_and_cluster(db_session, 500)
    detail = await service.get_cluster(db_session, cid)
    # бот + креатив = 1 − 0.5·0.7
    assert detail.confidence == pytest.approx(1 - 0.5 * 0.7)
    assert detail.requests == []  # у назначения установлен владелец — запрос не нужен
    assert any("creative_origin" in n.roles and n.value == "cr_one" for n in detail.nodes)
    assert not any(n.type == "legal_entity" for n in detail.nodes)


async def test_send_request_marks_domain_requested(db_session, neighbors) -> None:  # type: ignore[no-untyped-def]
    """7.5-113: отправка запроса на блокировку → домен ``requested`` (+ событие)."""
    fc = neighbors.collector
    for i, ch in enumerate(("rq_one", "rq_two")):
        fc.add(600 + i, ch, "promokod: REQ1", links=["https://mirror-rq.example/"])
    for pid in (600, 601):
        await service.ingest_post(db_session, pid, resolve=False)
    db_row = await db_session.get(Domain, "mirror-rq.example")
    db_row.status = "mirror"
    db_row.mirror_of = "blocked-rq.example"
    await db_session.flush()
    cid = await service.expand_and_cluster(db_session, 600)
    reqs = {(r.addressee, r.target): r for r in await service.list_requests(db_session, cluster_id=cid)}
    assert set(reqs) == {("registrar", "mirror-rq.example"), ("hosting", "mirror-rq.example")}
    sent = await service.send_request(db_session, reqs[("registrar", "mirror-rq.example")].id, "inspector")
    assert sent.status == "sent" and sent.sent_by == "inspector"
    assert await service.domain_status(db_session, "mirror-rq.example") == "requested"
    assert await service.is_blocked_or_mirror(db_session, "mirror-rq.example")  # mirror_of сохранён
    ev = [e.data for e in await _events(db_session, DOMAIN_STATUS_CHANGED)]
    assert {"domain": "mirror-rq.example", "old_status": "mirror", "new_status": "requested"}.items() <= ev[-1].items()
    with pytest.raises(ValueError):
        await service.send_request(db_session, sent.id, "inspector")
    assert await service.send_request(db_session, 999999, "inspector") is None


async def test_request_draft_texts(db_session, neighbors) -> None:  # type: ignore[no-untyped-def]
    """7.5 п. 10 / 0 п. 5: в черновиках нет «домена домена», «заблокированного: —», статус — по-русски."""
    fc = neighbors.collector
    for i, ch in enumerate(("dt_one", "dt_two")):
        fc.add(800 + i, ch, "promokod: DRAFT1", links=["https://mirror-dt.example/"])
    for i, ch in enumerate(("dn_one", "dn_two")):
        fc.add(810 + i, ch, "promokod: DRAFT2", links=["https://plain-dt.example/"])
    for pid in fc.posts:
        await service.ingest_post(db_session, pid, resolve=False)
    row = await db_session.get(Domain, "mirror-dt.example")
    row.status, row.mirror_of = "mirror", "blocked-dt.example"
    await db_session.flush()
    mirror_cid = await service.expand_and_cluster(db_session, 800)
    plain_cid = await service.expand_and_cluster(db_session, 810)
    mirror = {r.addressee: r.draft_text for r in await service.list_requests(db_session, cluster_id=mirror_cid)}
    plain = {r.addressee: r.draft_text for r in await service.list_requests(db_session, cluster_id=plain_cid)}
    assert set(mirror) == set(plain) == {"registrar", "hosting"}
    for txt in (*mirror.values(), *plain.values()):
        assert "домена домена" not in txt and "сайта сайта" not in txt
        assert "заблокированного: —" not in txt and "$" not in txt
        assert not re.search(r"Статус домена в системе: [a-z_]+\b", txt)
    assert "Кому: Регистратор домена mirror-dt.example\n" in mirror["registrar"]
    assert "Кому: Хостинг-провайдер сайта mirror-dt.example\n" in mirror["hosting"]
    for txt in mirror.values():
        assert "Статус домена в системе: зеркало заблокированного домена blocked-dt.example\n" in txt
    for txt in plain.values():
        assert "Статус домена в системе: новый\n" in txt and "зеркало" not in txt
    # отправленный запрос → домен requested; при пересборке черновик второго адресата обновляется
    reg = next(r for r in await service.list_requests(db_session, cluster_id=mirror_cid) if r.addressee == "registrar")
    await service.send_request(db_session, reg.id, "inspector")
    await service.rebuild_clusters(db_session)
    hosting = next(
        r for r in await service.list_requests(db_session, cluster_id=mirror_cid) if r.addressee == "hosting"
    )
    assert "Статус домена в системе: запрошена блокировка (зеркало заблокированного домена blocked-dt.example)" in (
        hosting.draft_text
    )
    assert service._domain_status_text(None) == "нет данных"
    for status, title in service.DOMAIN_STATUS_TITLES.items():
        assert service._domain_status_text(Domain(domain="x.example", status=status)) == title


async def test_draft_payment_request(db_session, neighbors) -> None:  # type: ignore[no-untyped-def]
    """Шаблон payment.md: черновик создаёт инспектор вручную; телефоны — маской, без подстановок-хвостов."""
    await _two_networks(db_session, neighbors.collector)
    cid = await service.expand_and_cluster(db_session, 100, red_post_ids={100})
    req = await service.draft_payment_request(db_session, cid, "https://WWW.Pay-Net.example/checkout?x=1")
    assert req is not None
    assert (req.addressee, req.target_type, req.target, req.status) == ("payment", "domain", "pay-net.example", "draft")
    txt = req.draft_text
    assert txt.startswith("Исх. № KZ-")
    assert "Кому: Платёжная система\n" in txt and "О ресурсе: pay-net.example" in txt
    assert "@net_a_one" in txt and "AAAA1" in txt and "$" not in txt
    assert not re.search(r"998\d{9}|000-00-11", txt)
    again = await service.draft_payment_request(db_session, cid, "pay-net.example")
    assert again is not None and again.id == req.id  # повтор обновляет тот же черновик
    bot = await service.draft_payment_request(db_session, cid, "@Pay_Net_Bot")
    assert bot is not None and (bot.target_type, bot.target) == ("bot", "@pay_net_bot")
    assert await service.draft_payment_request(db_session, 999999, "pay.example") is None
    with pytest.raises(ValueError):
        await service.draft_payment_request(db_session, cid, "@")
    # бот-назначение кластера → Telegram: без строк про домен
    tg = next(r for r in await service.list_requests(db_session, cluster_id=cid) if r.addressee == "telegram")
    assert "Кому: Telegram (администрация платформы)\n" in tg.draft_text
    assert "Статус домена" not in tg.draft_text and "$" not in tg.draft_text


async def test_export_blocklist_csv_xlsx(db_session) -> None:  # type: ignore[no-untyped-def]
    await service.import_blocked_domains(db_session, [{"domain": "b1.example", "reason": "азарт"}])
    db_session.add_all(
        [
            Domain(domain="m1.example", status="mirror", mirror_of="b1.example", trackers=["metrika:1234567"]),
            Domain(domain="n1.example", status="new"),
        ]
    )
    await db_session.flush()
    data, ctype, name = await service.export_blocklist(db_session, "csv")
    assert ctype.startswith("text/csv") and name.endswith(".csv")
    rows = list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"))))
    assert [(r["domain"], r["status"]) for r in rows] == [("b1.example", "blocked"), ("m1.example", "mirror")]
    assert rows[1]["mirror_of"] == "b1.example" and rows[0]["reason"] == "азарт"
    data, ctype, name = await service.export_blocklist(db_session, "xlsx")
    assert name.endswith(".xlsx") and "spreadsheetml" in ctype
    ws = load_workbook(io.BytesIO(data)).active
    values = [[c.value for c in row] for row in ws.iter_rows()]
    assert values[0][:2] == ["domain", "status"] and [v[0] for v in values[1:]] == ["b1.example", "m1.example"]
    with pytest.raises(ValueError):
        await service.export_blocklist(db_session, "pdf")


async def test_seed_blocked_domains(db_session) -> None:  # type: ignore[no-untyped-def]
    from kuzatuv.graph import seed

    report = await seed.seed(db_session)
    assert report.created >= 1 and not report.rejected
    blocked = [d.domain for d in await service.list_domains(db_session, "blocked")]
    assert "luckyspin.example" in blocked
    again = await seed.seed(db_session)
    assert again.created == 0 and again.unchanged == report.accepted


async def test_node_types_check_constraint(db_session) -> None:  # type: ignore[no-untyped-def]
    """В графе нет узлов «человек»: CHECK на 9 типов из 7.5."""
    from sqlalchemy.exc import IntegrityError

    with pytest.raises(IntegrityError):
        await db_session.execute(text("INSERT INTO graph.nodes(type, value) VALUES ('person', 'x')"))
    await db_session.rollback()
    with pytest.raises(ValueError):
        await service._upsert_node(db_session, "person", "x")


async def test_requests_unique_per_cluster_target(db_session, neighbors) -> None:  # type: ignore[no-untyped-def]
    fc = neighbors.collector
    for i, ch in enumerate(("uq_one", "uq_two")):
        fc.add(700 + i, ch, "@uq_shop_bot promokod: UQ123")
    for pid in (700, 701):
        await service.ingest_post(db_session, pid, resolve=False)
    cid = await service.expand_and_cluster(db_session, 700)
    await service.rebuild_clusters(db_session)
    count = (
        await db_session.execute(select(func.count()).select_from(Request).where(Request.cluster_id == cid))
    ).scalar()
    assert count == 1


# --------------------------------------------------------------------------- контракты событий graph

CONTRACTS = __import__("pathlib").Path(__file__).resolve().parents[2] / "contracts" / "events"
_JSON_TYPES = {"integer": int, "string": str, "array": list, "object": dict, "number": (int, float), "null": type(None)}


def _check_contract(event_type: str, data: dict) -> None:
    import json

    schema = json.loads((CONTRACTS / f"{event_type}.json").read_text(encoding="utf-8"))
    for key in schema["required"]:
        assert key in data, (event_type, key)
    for key, prop in schema["properties"].items():
        if key not in data or "type" not in prop:
            continue
        types = prop["type"] if isinstance(prop["type"], list) else [prop["type"]]
        assert isinstance(data[key], tuple(_JSON_TYPES[t] for t in types)), (event_type, key, data[key])
        if "enum" in prop:
            assert data[key] in prop["enum"], (event_type, key)


async def test_published_events_match_contracts(db_session, neighbors) -> None:  # type: ignore[no-untyped-def]
    await service.import_blocked_domains(db_session, ["blocked-c.example"])
    await _two_networks(db_session, neighbors.collector)
    neighbors.collector.add(150, "net_a_one", "promokod: AAAA1", mentions=["unknown_chan"])
    await service.ingest_post(db_session, 150, resolve=False)
    await service.expand_and_cluster(db_session, 100, red_post_ids={100})
    seen = set()
    for type_ in (CLUSTER_UPDATED, NETWORK_FOUND, DOMAIN_STATUS_CHANGED):
        events = await _events(db_session, type_)
        assert events, type_
        for e in events:
            _check_contract(type_, e.data)
            assert e.source == "kuzatuv/graph"
            seen.add(type_)
    assert seen == {CLUSTER_UPDATED, NETWORK_FOUND, DOMAIN_STATUS_CHANGED}
    discovered = await _events(db_session, SOURCE_DISCOVERED)
    assert [e.data["username"] for e in discovered] == ["unknown_chan"]
    if (CONTRACTS / f"{SOURCE_DISCOVERED}.json").exists():
        _check_contract(SOURCE_DISCOVERED, discovered[0].data)


async def test_only_illegal_ads_start_network_and_letters(db_session, neighbors, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Реклама рассрочки в новостном канале не строит сеть и не просит заблокировать его сайт."""
    from kuzatuv.graph.models import Edge, Node

    codes = {1: "zero_installment", 2: "forbidden_topic"}

    def signal(post_id: int) -> SimpleNamespace:
        return SimpleNamespace(status="red", features=[{"code": codes[post_id]}])

    async def latest(session, post_id):  # type: ignore[no-untyped-def]
        return signal(post_id)

    async def many(session, ids):  # type: ignore[no-untyped-def]
        return {i: signal(i) for i in ids}

    monkeypatch.setattr(neighbors.classificator, "get_latest_signal", latest, raising=False)
    monkeypatch.setattr(neighbors.classificator, "get_latest_signals", many, raising=False)
    assert not await service.starts_network(db_session, 1)
    assert await service.starts_network(db_session, 2)

    channel = Node(type="channel", value="c")
    news, casino = Node(type="domain", value="news.example"), Node(type="domain", value="casino.example")
    db_session.add_all([channel, news, casino])
    await db_session.flush()
    for node, post_id in ((news, 1), (casino, 2)):
        db_session.add(Edge(src_node=channel.id, dst_node=node.id, evidence="domain", weight=0.7, post_id=post_id))
    await db_session.flush()
    assert await service._blockable(db_session, [news.id, casino.id]) == {casino.id}
