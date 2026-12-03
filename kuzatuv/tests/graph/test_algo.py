"""Алгоритмы graph без БД: noisy-OR, BFS, union-find + Louvain, роли, первоисточник, гипотезы (7.5 п. 3–8)."""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta

import pytest

from kuzatuv.graph import algo
from kuzatuv.graph.algo import EdgeInfo, NodeInfo

# --------------------------------------------------------------------------- noisy-OR


def test_noisy_or_formula() -> None:
    assert algo.noisy_or([]) == 0.0
    assert algo.noisy_or([0.7]) == pytest.approx(0.7)
    assert algo.noisy_or([0.5, 0.5]) == pytest.approx(0.75)
    assert algo.noisy_or([0.6, 0.5, 0.5, 0.4]) == pytest.approx(1 - 0.4 * 0.5 * 0.5 * 0.6)


def test_noisy_or_metrika_promo_bot_is_090() -> None:
    """Приёмка 7.5: ID Метрики + промокод + бот → 0.90 (1 − 0.4·0.5·0.5)."""
    assert algo.pair_confidence(["tracker", "promo", "bot"]) == pytest.approx(0.90)
    assert algo.pair_confidence(["tracker", "promo", "bot"]) == pytest.approx(1 - 0.4 * 0.5 * 0.5)


def test_noisy_or_domain_and_its_tracker_one_group() -> None:
    """Домен и его трекер — одна группа (максимум): 0.7, а не 0.88."""
    assert algo.pair_confidence(["domain", "tracker"]) == pytest.approx(0.7)
    assert algo.pair_confidence(["domain", "tracker", "tracker"]) == pytest.approx(0.7)
    assert algo.pair_confidence(["tracker"]) == pytest.approx(0.6)


def test_noisy_or_weights_table() -> None:
    assert algo.EVIDENCE_WEIGHTS["domain"] == 0.7
    assert algo.EVIDENCE_WEIGHTS["tracker"] == 0.6
    assert algo.EVIDENCE_WEIGHTS["promo"] == 0.5
    assert algo.EVIDENCE_WEIGHTS["bot"] == 0.5
    assert algo.EVIDENCE_WEIGHTS["phone"] == 0.4
    assert algo.EVIDENCE_WEIGHTS["text"] == 0.35
    assert algo.EVIDENCE_WEIGHTS["creative"] == 0.3
    assert algo.pair_confidence(["phone"]) == pytest.approx(0.4)
    assert algo.pair_confidence(["text", "creative"]) == pytest.approx(1 - 0.65 * 0.7)
    # два разных промокода — одна группа «промокод»
    assert algo.pair_confidence(["promo", "promo"]) == pytest.approx(0.5)


# --------------------------------------------------------------------------- BFS


def _neighbors(edges: list[EdgeInfo]):  # type: ignore[no-untyped-def]
    calls: list[set[int]] = []

    async def fn(frontier: set[int]) -> list[EdgeInfo]:
        calls.append(set(frontier))
        return [e for e in edges if e.src in frontier or e.dst in frontier]

    fn.calls = calls  # type: ignore[attr-defined]
    return fn


def _e(i: int, a: int, b: int, ev: str = "domain", w: float | None = None, **kw) -> EdgeInfo:  # type: ignore[no-untyped-def]
    return EdgeInfo(
        id=i, src=a, dst=b, evidence=ev, weight=algo.EVIDENCE_WEIGHTS.get(ev, 0.0) if w is None else w, **kw
    )


async def test_bfs_depth_limited_to_3_on_chain_of_5() -> None:
    # цепочка 1-2-3-4-5-6 сильными рёбрами
    edges = [_e(i, i, i + 1) for i in range(1, 6)]
    res = await algo.bfs_expand([1], _neighbors(edges))
    assert res.nodes == {1, 2, 3, 4}
    assert res.depth_reached == 3
    assert res.stopped == "depth"


async def test_bfs_node_limit_500() -> None:
    # звезда из 2000 листьев
    edges = [_e(i, 0, i) for i in range(1, 2001)]
    res = await algo.bfs_expand([0], _neighbors(edges))
    assert len(res.nodes) == 500
    assert res.stopped == "nodes"
    res_small = await algo.bfs_expand([0], _neighbors(edges), max_nodes=10)
    assert len(res_small.nodes) == 10


async def test_bfs_stops_without_new_strong_edges() -> None:
    # 1 -promo(сильное)- 2 -phone(слабое)- 3 -domain- 4
    edges = [_e(1, 1, 2, "promo"), _e(2, 2, 3, "phone"), _e(3, 3, 4, "domain")]
    neighbors = _neighbors(edges)
    res = await algo.bfs_expand([1], neighbors)
    # шаг 2 дал только слабое ребро → узел 3 добавлен, дальше не идём (4 не достигнут)
    assert res.nodes == {1, 2, 3}
    assert res.stopped == "no_strong_edges"
    assert len(neighbors.calls) == 2


async def test_bfs_ignores_mentions() -> None:
    edges = [_e(1, 1, 2, "mention", 0.0), _e(2, 1, 3, "bot")]
    res = await algo.bfs_expand([1], _neighbors(edges))
    assert 2 not in res.nodes and 3 in res.nodes


# --------------------------------------------------------------------------- склейка


def test_union_find() -> None:
    uf = algo.UnionFind([1, 2, 3, 4])
    uf.union(1, 2)
    uf.union(3, 4)
    uf.union(2, 4)
    assert uf.find(4) == 1
    assert uf.groups() == {1: {1, 2, 3, 4}}


def test_communities_union_find_then_louvain() -> None:
    """Каналы с общим доменом/трекером склеиваются union-find; несвязанные сети и шум — отдельно."""
    # сеть 1: каналы 1,2,3 → домен 10 (сильная улика); сеть 2: каналы 4,5 → промокод 20 и бот 21
    # шум: канал 6 → свой домен 30
    edges = [
        _e(1, 1, 10),
        _e(2, 2, 10),
        _e(3, 3, 10),
        _e(4, 4, 20, "promo"),
        _e(5, 5, 20, "promo"),
        _e(6, 4, 21, "bot"),
        _e(7, 5, 21, "bot"),
        _e(8, 6, 30),
    ]
    nodes = {1, 2, 3, 4, 5, 6, 10, 20, 21, 30}
    communities = algo.detect_communities(nodes, edges)
    as_sets = [frozenset(c) for c in communities]
    assert frozenset({1, 2, 3, 10}) in as_sets
    assert frozenset({4, 5, 20, 21}) in as_sets
    assert frozenset({6, 30}) in as_sets
    assert len(communities) == 3


def test_communities_deterministic() -> None:
    edges = [_e(i, i % 7, 100 + i % 5, "promo") for i in range(40)]
    nodes = {e.src for e in edges} | {e.dst for e in edges}
    assert algo.detect_communities(nodes, edges) == algo.detect_communities(nodes, edges)


def test_louvain_called_with_weight_and_seed(monkeypatch: pytest.MonkeyPatch) -> None:
    import networkx as nx

    seen: dict[str, object] = {}
    original = nx.community.louvain_communities

    def spy(graph, **kwargs):  # type: ignore[no-untyped-def]
        seen.update(kwargs)
        return original(graph, **kwargs)

    monkeypatch.setattr(nx.community, "louvain_communities", spy)
    algo.detect_communities({1, 2}, [_e(1, 1, 2, "promo")])
    assert seen["weight"] == "weight" and seen["seed"] == 42
    assert seen["resolution"] == algo.LOUVAIN_RESOLUTION


def test_communities_weak_bridge_keeps_networks_apart() -> None:
    """Две сети (промокод+бот у каждой), связанные одним общим телефоном, не склеиваются."""
    edges = []
    i = 0
    for base, promo, bot in ((1, 100, 101), (10, 110, 111)):
        for ch in range(base, base + 4):
            i += 1
            edges.append(_e(i, ch, promo, "promo"))
            i += 1
            edges.append(_e(i, ch, bot, "bot"))
    edges += [_e(500, 1, 900, "phone"), _e(501, 10, 900, "phone")]
    nodes = {e.src for e in edges} | {e.dst for e in edges}
    communities = algo.detect_communities(nodes, edges)
    channel_sets = [frozenset(n for n in c if n < 100) for c in communities]
    assert frozenset({1, 2, 3, 4}) in channel_sets
    assert frozenset({10, 11, 12, 13}) in channel_sets


# --------------------------------------------------------------------------- анализ кластера

T0 = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)


def _nodes(*items: tuple[int, str, str]) -> dict[int, NodeInfo]:
    return {i: NodeInfo(i, t, v) for i, t, v in items}


def test_analyze_roles_confidence_origin_operator() -> None:
    nodes = _nodes(
        (1, "channel", "a"),
        (2, "channel", "b"),
        (3, "channel", "c"),
        (10, "domain", "go.brand.example"),
        (11, "domain", "brand.example"),
        (12, "tracker", "metrika:111111"),
        (13, "promo", "LUCKY777"),
        (14, "bot", "brand_bot"),
    )
    edges: list[EdgeInfo] = []
    i = 0
    for k, ch in enumerate((1, 2, 3)):
        post = 100 + k
        ts = T0 + timedelta(minutes=10 * k)
        url = f"https://go.brand.example/?aff={ch}"
        for dst, ev, detail in (
            (10, "domain", {"kind": "href", "url": url}),
            (11, "domain", {"kind": "final", "url": url}),
            (12, "tracker", None),
            (13, "promo", None),
            (14, "bot", None),
        ):
            i += 1
            edges.append(_e(i, ch, dst, ev, post_id=post, seen_at=ts, detail=detail))
    edges.append(_e(99, 10, 11, "redirect"))
    edges.append(_e(98, 11, 12, "tracker"))
    res = algo.analyze_cluster(set(nodes), nodes, edges, domain_trackers={"brand.example": ["metrika:111111"]})
    assert res.publishers == [1, 2, 3]
    assert all("publisher" in res.roles[c] for c in (1, 2, 3))
    assert "destination" in res.roles[11] and "destination" in res.roles[14]
    assert "destination" not in res.roles[10]  # промежуточный домен цепочки
    assert res.roles[13] == {"evidence"}
    # site(0.7) + promo + bot = 1 − 0.3·0.5·0.5
    assert res.confidence == pytest.approx(1 - 0.3 * 0.5 * 0.5)
    assert res.origin_node_id in {11, 14}
    assert res.pagerank[res.origin_node_id] == max(res.pagerank[n] for n in (11, 14))
    assert math.isclose(sum(res.hypotheses.values()), 1.0, abs_tol=1e-9)
    assert max(res.hypotheses, key=res.hypotheses.get) == "operator"
    assert res.features["affiliate_params"] is True


def test_origin_tie_broken_by_earlier_creative() -> None:
    """Равный PageRank у двух назначений → первоисточник тот, к кому креатив пришёл раньше."""
    nodes = _nodes((1, "channel", "a"), (2, "channel", "b"), (20, "bot", "late_bot"), (21, "bot", "early_bot"))
    edges = [
        _e(1, 1, 20, "bot", post_id=1, seen_at=T0 + timedelta(hours=2)),
        _e(2, 2, 20, "bot", post_id=2, seen_at=T0 + timedelta(hours=2)),
        _e(3, 1, 21, "bot", post_id=3, seen_at=T0),
        _e(4, 2, 21, "bot", post_id=4, seen_at=T0 + timedelta(hours=3)),
    ]
    res = algo.analyze_cluster(set(nodes), nodes, edges)
    assert res.pagerank[20] == pytest.approx(res.pagerank[21])
    assert res.origin_node_id == 21


def test_intermediary_waves_and_brands() -> None:
    """Одинаковый креатив в 3+ каналах за 60 мин и разные конечные бренды → роль/гипотеза intermediary."""
    nodes = _nodes(
        (1, "channel", "a"),
        (2, "channel", "b"),
        (3, "channel", "c"),
        (10, "domain", "adhub.example"),
        (11, "domain", "slim.example"),
        (12, "domain", "vita.example"),
        (13, "domain", "nutri.example"),
        (14, "creative_group", "7"),
    )
    edges: list[EdgeInfo] = []
    for k, (ch, brand) in enumerate(((1, 11), (2, 12), (3, 13))):
        ts = T0 + timedelta(minutes=15 * k)
        url = f"https://adhub.example/go/{k}/"
        edges += [
            _e(10 * ch + 1, ch, 10, "domain", post_id=ch, seen_at=ts, detail={"kind": "href", "url": url}),
            _e(10 * ch + 2, ch, brand, "domain", post_id=ch, seen_at=ts, detail={"kind": "final", "url": url}),
            _e(10 * ch + 3, ch, 14, "creative", post_id=ch, seen_at=ts),
            _e(100 + ch, 10, brand, "redirect"),
        ]
    res = algo.analyze_cluster(set(nodes), nodes, edges)
    assert "intermediary" in res.roles[10]  # хаб ведёт на 3 бренда
    assert "intermediary" in res.roles[14]
    assert "creative_origin" in res.roles[1]  # канал a — креатив раньше всех
    assert len(res.features["brands"]) == 3
    assert max(res.hypotheses, key=res.hypotheses.get) == "intermediary"
    assert math.isclose(sum(res.hypotheses.values()), 1.0, abs_tol=1e-9)


def test_no_wave_when_spread_over_hours() -> None:
    nodes = _nodes((1, "channel", "a"), (2, "channel", "b"), (3, "channel", "c"), (14, "creative_group", "7"))
    edges = [_e(i, i, 14, "creative", post_id=i, seen_at=T0 + timedelta(minutes=50 * i)) for i in (1, 2, 3)]
    res = algo.analyze_cluster(set(nodes), nodes, edges)
    assert res.features["waves"] == []
    assert "creative_origin" in res.roles[1]


def test_coincidence_only_weak_evidence() -> None:
    nodes = _nodes((1, "channel", "a"), (2, "channel", "b"), (30, "phone_hash", "f" * 64))
    edges = [_e(1, 1, 30, "phone", post_id=1, seen_at=T0), _e(2, 2, 30, "phone", post_id=2, seen_at=T0)]
    res = algo.analyze_cluster(set(nodes), nodes, edges)
    assert res.confidence == pytest.approx(0.4)
    assert res.features["weak_only"] is True
    assert max(res.hypotheses, key=res.hypotheses.get) == "coincidence"
    assert math.isclose(sum(res.hypotheses.values()), 1.0, abs_tol=1e-9)


def test_media_fallback_detects_same_creative() -> None:
    """Без smart_search одинаковый файл картинки (sha256) — тот же креатив для волн/creative_origin."""
    nodes = _nodes((1, "channel", "a"), (2, "channel", "b"), (3, "channel", "c"), (20, "promo", "X1234"))
    edges = [_e(i, i, 20, "promo", post_id=i, seen_at=T0 + timedelta(minutes=5 * (3 - i))) for i in (1, 2, 3)]
    res = algo.analyze_cluster(set(nodes), nodes, edges, post_media={1: ["s" * 64], 2: ["s" * 64], 3: ["s" * 64]})
    assert len(res.features["waves"]) == 1
    assert "creative_origin" in res.roles[3]


def test_fingerprint_stable() -> None:
    nodes = _nodes((1, "channel", "a"), (2, "channel", "b"), (20, "promo", "X1234"))
    edges = [_e(1, 1, 20, "promo", post_id=1), _e(2, 2, 20, "promo", post_id=2)]
    a = algo.analyze_cluster(set(nodes), nodes, edges)
    b = algo.analyze_cluster(set(nodes), nodes, edges)
    assert a.fingerprint() == b.fingerprint()
