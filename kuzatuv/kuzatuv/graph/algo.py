"""Алгоритмы graph (раздел 7.5 ТЗ, пункты 3–8) — чистые функции над узлами и рёбрами, без БД.

* :func:`noisy_or`, :func:`pair_confidence` — уверенность «один заказчик» для пары каналов:
  ``P = 1 − Π(1 − wᵢ)`` по группам улик; домен и его трекер — одна группа (берётся максимум).
* :func:`bfs_expand` — расширение от узлов затравки: глубина ≤ 3, узлов ≤ 500, остановка, если на шаге нет
  новых сильных рёбер.
* :func:`detect_communities` — union-find по сильным уликам (domain, tracker), затем
  ``networkx.community.louvain_communities(weight="weight", seed=42)`` по всему подграфу.
* :func:`analyze_cluster` — уверенность кластера, роли (publisher / destination / intermediary /
  creative_origin), первоисточник (destination с максимальным PageRank, при равенстве — чей креатив раньше),
  гипотезы operator / intermediary / coincidence (в сумме 1).

Узлов «человек» нет: телефон — узел ``phone_hash`` со значением HMAC (раздел 2).
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

import networkx as nx

from .evidence import has_affiliate_params

ALGO_VERSION = "graph-1.0"

#: Веса улик (таблица 7.5, п. 5)
EVIDENCE_WEIGHTS: dict[str, float] = {
    "domain": 0.7,  # общий домен
    "tracker": 0.6,  # общий трекер
    "promo": 0.5,  # общий промокод
    "bot": 0.5,  # общий бот
    "phone": 0.4,  # общий хеш телефона
    "text": 0.35,  # тот же текст (MinHash ≥ 0.8)
    "creative": 0.3,  # креатив ≥ 88
    "redirect": 0.7,  # домен → домен по цепочке редиректов (тот же сайт)
}
#: Тип узла-сущности → тип улики
NODE_EVIDENCE: dict[str, str] = {
    "domain": "domain",
    "tracker": "tracker",
    "promo": "promo",
    "bot": "bot",
    "phone_hash": "phone",
    "text_print": "text",
    "creative_group": "creative",
}
#: Группы улик для noisy-OR: домен и его трекер — одна группа «сайт» (берётся максимум, 7.5 п. 5)
EVIDENCE_GROUP: dict[str, str] = {
    "domain": "site",
    "tracker": "site",
    "redirect": "site",
    "promo": "promo",
    "bot": "bot",
    "phone": "phone",
    "text": "text",
    "creative": "creative",
}
#: Сильные улики для union-find (7.5 п. 4: domain, tracker; redirect — связь домен→домен того же сайта)
STRONG_EVIDENCE = frozenset({"domain", "tracker", "redirect"})
#: «Сильное ребро» для остановки BFS: вес ≥ 0.5 (домен, трекер, промокод, бот).
#: TODO(вопрос): в ТЗ не уточнено; если сильными считать только domain/tracker, сети на промокоде+боте не расширятся.
BFS_STRONG_MIN_WEIGHT = 0.5
BFS_MAX_DEPTH = 3
BFS_MAX_NODES = 500
#: Рёбра, которые не являются уликой «один заказчик» (не участвуют в склейке и уверенности)
NON_EVIDENCE = frozenset({"mention", "owner"})
#: Волна: одинаковый креатив в 3+ каналах за 60 минут (7.5 п. 6)
WAVE_MIN_CHANNELS = 3
WAVE_WINDOW = timedelta(minutes=60)
#: Параметр resolution Louvain. При 1.0 (умолчание networkx) маленькая двудольная сеть «каналы — общий промокод и
#: бот» (K_{n,2}) имеет одинаковую модулярность целиком и разрезанной пополам, и Louvain её рвёт; при < 1 сеть
#: остаётся целой, а слабо связанные сети (один общий телефон) всё равно разделяются.
#: TODO(вопрос): ТЗ задаёт только weight и seed; 0.5 подобрано на синтетике и юнит-тестах.
LOUVAIN_RESOLUTION = 0.5
#: Равенство PageRank (п. 7) — с точностью до 1e-9
PAGERANK_TIE_EPS = 1e-9


@dataclass(frozen=True)
class NodeInfo:
    id: int
    type: str
    value: str
    label: str | None = None

    @property
    def key(self) -> str:
        return f"{self.type}:{self.value}"


@dataclass(frozen=True)
class EdgeInfo:
    id: int
    src: int
    dst: int
    evidence: str
    weight: float
    post_id: int | None = None
    seen_at: datetime | None = None
    detail: Mapping[str, Any] | None = None

    @property
    def kind(self) -> str | None:
        return (self.detail or {}).get("kind")

    @property
    def url(self) -> str | None:
        url = (self.detail or {}).get("url")
        return url if isinstance(url, str) else None


# --------------------------------------------------------------------------- noisy-OR


def noisy_or(weights: Iterable[float]) -> float:
    """``P = 1 − Π(1 − wᵢ)``."""
    prod = 1.0
    for w in weights:
        prod *= 1.0 - max(0.0, min(1.0, float(w)))
    return 1.0 - prod


def group_weights(evidence_types: Iterable[str]) -> dict[str, float]:
    """Общие улики пары → максимум веса по группе (домен и трекер — одна группа «site»)."""
    groups: dict[str, float] = {}
    for ev in evidence_types:
        weight = EVIDENCE_WEIGHTS.get(ev)
        group = EVIDENCE_GROUP.get(ev)
        if weight is None or group is None:
            continue
        groups[group] = max(groups.get(group, 0.0), weight)
    return groups


def pair_confidence(evidence_types: Iterable[str]) -> float:
    """Уверенность «один заказчик» для пары каналов по типам их общих улик.

    Пример приёмки 7.5: Метрика (0.6) + промокод (0.5) + бот (0.5) → ``1 − 0.4·0.5·0.5 = 0.90``;
    домен + его трекер → 0.7 (одна группа), а не 0.88.
    """
    return noisy_or(group_weights(evidence_types).values())


# --------------------------------------------------------------------------- BFS


@dataclass
class BfsResult:
    nodes: set[int]
    depth_reached: int
    stopped: str  # "depth" / "nodes" / "no_strong_edges" / "exhausted"


async def bfs_expand(
    seeds: Iterable[int],
    neighbors: Callable[[set[int]], Awaitable[list[EdgeInfo]]],
    *,
    max_depth: int = BFS_MAX_DEPTH,
    max_nodes: int = BFS_MAX_NODES,
    strong_min_weight: float = BFS_STRONG_MIN_WEIGHT,
) -> BfsResult:
    """BFS по общим уликам от узлов затравки.

    ``await neighbors(frontier)`` возвращает рёбра, инцидентные узлам frontier. Глубина — число шагов от затравки
    (≤ ``max_depth``); всего узлов ≤ ``max_nodes``; если на шаге нет ни одного нового сильного ребра
    (вес ≥ ``strong_min_weight``), узлы этого шага добавляются, но расширение прекращается.
    """
    visited: set[int] = set()
    for node in seeds:
        if len(visited) >= max_nodes:
            break
        visited.add(node)
    frontier = set(visited)
    seen_edges: set[int] = set()
    depth = 0
    stopped = "exhausted"
    while frontier:
        if depth >= max_depth:
            stopped = "depth"
            break
        edges = [e for e in await neighbors(frontier) if e.evidence not in NON_EVIDENCE and e.id not in seen_edges]
        depth += 1
        new_strong = False
        next_frontier: set[int] = set()
        for edge in sorted(edges, key=lambda e: (-e.weight, e.id)):
            seen_edges.add(edge.id)
            if edge.weight >= strong_min_weight:
                new_strong = True
            for node in (edge.src, edge.dst):
                if node in visited:
                    continue
                if len(visited) >= max_nodes:
                    stopped = "nodes"
                    break
                visited.add(node)
                next_frontier.add(node)
        if stopped == "nodes":
            break
        if not new_strong:
            stopped = "no_strong_edges"
            break
        frontier = next_frontier
    return BfsResult(nodes=visited, depth_reached=depth, stopped=stopped)


# --------------------------------------------------------------------------- склейка


class UnionFind:
    def __init__(self, items: Iterable[int] = ()) -> None:
        self.parent: dict[int, int] = {}
        for item in items:
            self.parent[item] = item

    def find(self, x: int) -> int:
        self.parent.setdefault(x, x)
        root = x
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[x] != root:
            self.parent[x], x = root, self.parent[x]
        return root

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            # детерминированно: корень — меньший id
            if rb < ra:
                ra, rb = rb, ra
            self.parent[rb] = ra

    def groups(self) -> dict[int, set[int]]:
        out: dict[int, set[int]] = defaultdict(set)
        for item in list(self.parent):
            out[self.find(item)].add(item)
        return dict(out)


def detect_communities(node_ids: Iterable[int], edges: Iterable[EdgeInfo]) -> list[set[int]]:
    """Склейка (7.5 п. 4): union-find по сильным уликам, затем Louvain по всему подграфу.

    Группы union-find сжимаются в один узел (их нельзя разорвать; внутренние рёбра — петлёй), между группами —
    сумма весов остальных рёбер; ``louvain_communities(weight="weight", seed=42)`` делит сжатый граф на
    сообщества.
    Несвязанные компоненты Louvain не объединяет — шум без общих улик не склеивается.
    """
    nodes = set(node_ids)
    edge_list = [e for e in edges if e.evidence not in NON_EVIDENCE and e.src in nodes and e.dst in nodes]
    uf = UnionFind(sorted(nodes))
    for edge in edge_list:
        if edge.evidence in STRONG_EVIDENCE:
            uf.union(edge.src, edge.dst)
    groups = uf.groups()
    graph = nx.Graph()
    graph.add_nodes_from(sorted(groups))
    for edge in edge_list:
        a, b = uf.find(edge.src), uf.find(edge.dst)
        # рёбра внутри группы union-find сохраняются петлёй: масса группы участвует в модулярности
        prev = graph.get_edge_data(a, b, default={"weight": 0.0})["weight"]
        graph.add_edge(a, b, weight=prev + edge.weight)
    res = LOUVAIN_RESOLUTION
    communities = nx.community.louvain_communities(graph, weight="weight", seed=42, resolution=res)
    result: list[set[int]] = []
    for community in communities:
        members: set[int] = set()
        for root in community:
            members |= groups[root]
        result.append(members)
    result.sort(key=lambda c: min(c))
    return result


# --------------------------------------------------------------------------- анализ кластера


@dataclass
class PairInfo:
    a: int
    b: int
    confidence: float
    groups: dict[str, float]
    shared: list[int]


@dataclass
class ClusterAnalysis:
    member_ids: set[int]
    publishers: list[int]
    confidence: float
    pairs: list[PairInfo]
    roles: dict[int, set[str]]
    origin_node_id: int | None
    hypotheses: dict[str, float]
    features: dict[str, Any] = field(default_factory=dict)
    pagerank: dict[int, float] = field(default_factory=dict)

    def fingerprint(self) -> str:
        payload = {
            "members": sorted(self.member_ids),
            "roles": {str(k): sorted(v) for k, v in sorted(self.roles.items())},
            "confidence": round(self.confidence, 4),
            "origin": self.origin_node_id,
            "hypotheses": {k: round(v, 4) for k, v in sorted(self.hypotheses.items())},
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def channel_entities(nodes: Mapping[int, NodeInfo], edges: Iterable[EdgeInfo]) -> dict[int, dict[int, str]]:
    """Канал → {узел-сущность: тип улики} по рёбрам ``channel —evidence→ entity``."""
    out: dict[int, dict[int, str]] = defaultdict(dict)
    for edge in edges:
        if edge.evidence in NON_EVIDENCE:
            continue
        src, dst = nodes.get(edge.src), nodes.get(edge.dst)
        if src is None or dst is None or src.type != "channel" or dst.type == "channel":
            continue
        ev = NODE_EVIDENCE.get(dst.type)
        if ev is not None:
            out[edge.src][edge.dst] = ev
    return out


def pairwise(channels: list[int], entities: Mapping[int, Mapping[int, str]]) -> list[PairInfo]:
    pairs: list[PairInfo] = []
    for i, a in enumerate(channels):
        ea = entities.get(a, {})
        for b in channels[i + 1 :]:
            eb = entities.get(b, {})
            shared = sorted(set(ea) & set(eb))
            if not shared:
                continue
            groups = group_weights(ea[n] for n in shared)
            pairs.append(PairInfo(a, b, noisy_or(groups.values()), groups, shared))
    return pairs


def cluster_confidence(channels: list[int], pairs: list[PairInfo]) -> float:
    """Уверенность кластера — «самое слабое звено» максимального остовного дерева пар каналов.

    Каждый канал связан с сетью цепочкой пар с уверенностью не ниже этого значения. Канал без общих улик
    с остальными → 0. TODO(вопрос): ТЗ задаёт уверенность для пары; агрегат по кластеру выбран нами.
    """
    if len(channels) < 2:
        return 0.0
    graph = nx.Graph()
    graph.add_nodes_from(channels)
    for pair in pairs:
        graph.add_edge(pair.a, pair.b, weight=pair.confidence)
    if not nx.is_connected(graph):
        return 0.0
    tree = nx.maximum_spanning_tree(graph, weight="weight")
    return min(d["weight"] for _, _, d in tree.edges(data=True))


def _brand_groups(domains: set[str], domain_trackers: Mapping[str, Iterable[str]]) -> list[set[str]]:
    """Конечные домены → бренды: домены с общим трекером — один бренд (зеркала одного сайта)."""
    uf: dict[str, str] = {d: d for d in domains}

    def find(x: str) -> str:
        while uf[x] != x:
            uf[x] = uf[uf[x]]
            x = uf[x]
        return x

    by_tracker: dict[str, list[str]] = defaultdict(list)
    for d in domains:
        for t in domain_trackers.get(d, ()):
            by_tracker[t].append(d)
    for ds in by_tracker.values():
        for other in ds[1:]:
            ra, rb = find(ds[0]), find(other)
            if ra != rb:
                uf[rb] = ra
    groups: dict[str, set[str]] = defaultdict(set)
    for d in domains:
        groups[find(d)].add(d)
    return list(groups.values())


def _has_wave(events: list[tuple[datetime, int]]) -> bool:
    """Есть окно 60 минут, в котором пост с креативом вышел в 3+ разных каналах."""
    events = sorted(events)
    for i, (start, _) in enumerate(events):
        channels = {ch for ts, ch in events[i:] if ts - start <= WAVE_WINDOW}
        if len(channels) >= WAVE_MIN_CHANNELS:
            return True
    return False


def analyze_cluster(
    member_ids: set[int],
    nodes: Mapping[int, NodeInfo],
    edges: list[EdgeInfo],
    *,
    domain_trackers: Mapping[str, Iterable[str]] | None = None,
    post_media: Mapping[int, Iterable[str]] | None = None,
) -> ClusterAnalysis:
    """Уверенность, роли, первоисточник и гипотезы для сообщества ``member_ids``.

    ``post_media`` (post_id → sha256 картинок) — запасной признак «тот же креатив» (одинаковый файл), если
    smart_search ещё не прислал ``creative.grouped.v1``.
    """
    domain_trackers = domain_trackers or {}
    post_media = post_media or {}
    inner = [e for e in edges if e.src in member_ids and e.dst in member_ids and e.evidence not in NON_EVIDENCE]

    publishers = sorted(
        n for n in member_ids if nodes[n].type == "channel" and any(e.src == n and e.post_id for e in inner)
    )
    entities = channel_entities(nodes, inner)
    pairs = pairwise(publishers, entities)
    confidence = cluster_confidence(publishers, pairs)

    roles: dict[int, set[str]] = defaultdict(set)
    for n in publishers:
        roles[n].add("publisher")

    redirects: dict[int, set[int]] = defaultdict(set)
    for e in inner:
        if e.evidence == "redirect" and e.src != e.dst:
            redirects[e.src].add(e.dst)

    # конечный домен поста: ребро kind=final, иначе домен из href без редиректа
    post_finals: dict[int, set[str]] = defaultdict(set)
    post_channel: dict[int, int] = {}
    post_seen: dict[int, datetime] = {}
    for e in inner:
        if not e.post_id or nodes[e.src].type != "channel":
            continue
        post_channel[e.post_id] = e.src
        if e.seen_at is not None:
            post_seen[e.post_id] = e.seen_at
        dst = nodes[e.dst]
        if dst.type == "domain" and (e.kind == "final" or (e.kind == "href" and e.dst not in redirects)):
            post_finals[e.post_id].add(dst.value)

    destinations: set[int] = set()
    for n in member_ids:
        info = nodes[n]
        if info.type == "bot" and any(e.dst == n and nodes[e.src].type == "channel" for e in inner):
            destinations.add(n)
        elif info.type == "domain" and n not in redirects and any(e.dst == n for e in inner):
            destinations.add(n)
    for n in destinations:
        roles[n].add("destination")

    all_finals: set[str] = set().union(*post_finals.values()) if post_finals else set()
    brands = _brand_groups(all_finals, domain_trackers)

    # посредник-хаб: домен, который ведёт на 2+ разных бренда
    value_to_id = {nodes[n].value: n for n in member_ids if nodes[n].type == "domain"}
    hubs: set[int] = set()
    for src, dsts in redirects.items():
        finals = {nodes[d].value for d in dsts if d in destinations}
        if len(_brand_groups(finals, domain_trackers)) >= 2:
            hubs.add(src)
            roles[src].add("intermediary")

    # креативы: creative_group / text_print из smart_search, запасной — одинаковый файл картинки
    creative_posts: dict[str, set[int]] = defaultdict(set)
    creative_nodes: dict[str, int] = {}
    for e in inner:
        dst = nodes[e.dst]
        if e.post_id and dst.type in {"creative_group", "text_print"}:
            creative_posts[dst.key].add(e.post_id)
            creative_nodes[dst.key] = e.dst
    if not any(nodes[n].type == "creative_group" for n in member_ids):
        for post_id in post_channel:
            for sha in post_media.get(post_id, ()):
                creative_posts[f"media:{sha}"].add(post_id)

    waves: list[dict[str, Any]] = []
    wave_any = False
    wave_multibrand = False
    for key, post_ids in sorted(creative_posts.items()):
        channels_of = {post_channel[p] for p in post_ids if p in post_channel}
        if len(channels_of) < 2:
            continue
        timed = [(post_seen[p], post_channel[p]) for p in post_ids if p in post_seen and p in post_channel]
        if timed:
            first_post = min(
                (p for p in post_ids if p in post_seen and p in post_channel), key=lambda p: (post_seen[p], p)
            )
            roles[post_channel[first_post]].add("creative_origin")
        is_wave = _has_wave(timed)
        finals = set().union(*(post_finals.get(p, set()) for p in post_ids))
        multibrand = len(_brand_groups(finals, domain_trackers)) >= 2
        if is_wave:
            wave_any = True
            waves.append({"creative": key, "channels": len(channels_of), "brands": sorted(finals)})
            if multibrand:
                wave_multibrand = True
                if key in creative_nodes:
                    roles[creative_nodes[key]].add("intermediary")

    for n in member_ids:
        if not roles.get(n):
            roles[n].add("evidence")

    # первоисточник: destination с максимальным PageRank (вес рёбер), при равенстве — чей креатив раньше
    digraph = nx.DiGraph()
    digraph.add_nodes_from(member_ids)
    for e in inner:
        prev = digraph.get_edge_data(e.src, e.dst, default={"weight": 0.0})["weight"]
        digraph.add_edge(e.src, e.dst, weight=prev + e.weight)
    pagerank: dict[int, float] = nx.pagerank(digraph, weight="weight") if digraph.number_of_edges() else {}
    candidates = sorted(destinations)
    origin: int | None = None
    if candidates:
        best = max(pagerank.get(n, 0.0) for n in candidates)
        tied = [n for n in candidates if best - pagerank.get(n, 0.0) <= PAGERANK_TIE_EPS]

        def sort_key(node_id: int) -> tuple[float, int]:
            times = [e.seen_at for e in inner if e.dst == node_id and e.seen_at is not None]
            return (min(times).timestamp() if times else float("inf"), node_id)

        origin = min(tied, key=sort_key)

    # гипотезы (7.5 п. 8), нормировка в сумму 1
    strong_shared = any("site" in p.groups for p in pairs)
    weak_only = not any(g in p.groups for p in pairs for g in ("site", "promo", "bot"))
    affiliate = any(e.url and has_affiliate_params(e.url) for e in inner)
    single_brand = len(brands) == 1
    raw = {
        "operator": 0.4 * strong_shared + 0.3 * single_brand + 0.3 * affiliate,
        "intermediary": 0.5 * wave_any + 0.4 * (len(brands) >= 2) + 0.1 * bool(hubs),
        "coincidence": (1.0 - confidence) + 0.8 * weak_only,
    }
    total = sum(raw.values())
    if total > 0:
        hypotheses = {k: v / total for k, v in raw.items()}
    else:
        hypotheses = {"operator": 0.0, "intermediary": 0.0, "coincidence": 1.0}

    features = {
        "strong_shared": strong_shared,
        "weak_only": weak_only,
        "affiliate_params": affiliate,
        "brands": [sorted(b) for b in sorted(brands, key=lambda b: sorted(b))],
        "waves": waves,
        "wave_multibrand": wave_multibrand,
        "hubs": sorted(nodes[h].value for h in hubs),
        "domains_by_value": sorted(value_to_id),
    }
    return ClusterAnalysis(
        member_ids=set(member_ids),
        publishers=publishers,
        confidence=confidence,
        pairs=pairs,
        roles=dict(roles),
        origin_node_id=origin,
        hypotheses=hypotheses,
        features=features,
        pagerank=pagerank,
    )
