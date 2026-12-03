"""Затравка кластеров (7.5 п. 1, раздел 13 M4): реклама КАЖДОЙ из 3 сетей синтетики — red по сидам правил 7.4
без данных соседей, поэтому classificator публикует ``ad.flagged.v1`` для всех трёх сетей и graph строит 3 кластера.

Сигнал считается настоящим ``classificator.scoring`` на сид-файлах knowledge (``data/seeds/knowledge``), текст и
ссылки поста — как их видит collector (``collector.parser.parse_channel_page`` страницы t.me/s синтетики).
Признаки соседей (``shared_promo_or_bot``, ``blocked_domain``, ``similar_to_confirmed``) намеренно не подаются:
с ними балл только растёт, а затравка не должна зависеть от порядка обработки событий.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from kuzatuv.classificator.scoring import CompiledRuleSet, ScoringInput, score_post
from kuzatuv.collector.parser import parse_channel_page
from kuzatuv.knowledge.seed import dictionary_terms

ROOT = Path(__file__).resolve().parents[2]
KNOWLEDGE_SEEDS = ROOT / "data" / "seeds" / "knowledge"
NEIGHBOR_FEATURES = {"shared_promo_or_bot", "blocked_domain", "similar_to_confirmed"}


def _seed_rule_set() -> CompiledRuleSet:
    """Активный набор правил версии 1 так, как его создаёт ``kuzatuv.knowledge.seed`` (пороги 30/60 — раздел 7.4)."""
    rules = json.loads((KNOWLEDGE_SEEDS / "rules.json").read_text(encoding="utf-8"))["rules"]
    dicts = json.loads((KNOWLEDGE_SEEDS / "dictionaries.json").read_text(encoding="utf-8"))["dictionaries"]
    return CompiledRuleSet.from_any(
        {
            "version": 1,
            "thresholds": {"yellow": 30, "red": 60},
            "rules": [
                {**{k: v for k, v in r.items() if k != "legal_text"}, "id": i} for i, r in enumerate(rules, start=1)
            ],
            "dictionaries": {
                d["code"]: {"code": d["code"], "terms": [t.model_dump() for t in dictionary_terms(d)]} for d in dicts
            },
        }
    )


@pytest.fixture(scope="module")
def rule_set() -> CompiledRuleSet:
    return _seed_rule_set()


@pytest.fixture(scope="module")
def scored(manifest: dict[str, Any], generated: dict[str, Path], rule_set: CompiledRuleSet) -> dict[str, Any]:
    """Сигнал каждого поста синтетики (ключ manifest → ScoringResult) по тексту/ссылкам из разбора collector."""
    by_id = {(p["username"], p["message_id"]): p for p in manifest["posts"]}
    out: dict[str, Any] = {}
    for ch in manifest["channels"]:
        page = parse_channel_page((generated["out"] / ch["page"]).read_text(encoding="utf-8"))
        for parsed in page.posts:
            post = by_id[(parsed.username, parsed.message_id)]
            inp = ScoringInput(
                text=parsed.text_raw,
                links=list(parsed.links),
                username=ch["username"],
                has_reklama_mark=parsed.has_reklama_mark,
            )
            out[post["key"]] = score_post(inp, rule_set)
    assert len(out) == len(manifest["posts"])
    return out


def test_rule_set_matches_tz_thresholds(rule_set: CompiledRuleSet) -> None:
    assert (rule_set.yellow, rule_set.red) == (30, 60)
    assert {r.feature: r.weight for r in rule_set.rules}["credit_no_warning"] == 15


@pytest.mark.parametrize("network", ["A", "B", "C"])
def test_every_network_ad_is_red_without_neighbors(
    network: str, manifest: dict[str, Any], scored: dict[str, Any]
) -> None:
    net = next(n for n in manifest["networks"] if n["code"] == network)
    exp_cluster = next(c for c in manifest["expected_clusters"] if c["network"] == network)
    assert exp_cluster["seed_status"] == "red" and exp_cluster["seed_min_score"] == 60
    assert exp_cluster["seed_post_keys"] == net["ad_post_keys"] and net["ad_post_keys"]
    posts = {p["key"]: p for p in manifest["posts"]}
    channels_with_red: set[str] = set()
    for key in net["ad_post_keys"]:
        result = scored[key]
        expected = posts[key]["expected"]
        codes = [f["code"] for f in result.features]
        assert not NEIGHBOR_FEATURES & set(codes), (key, codes)
        assert result.status == "red" == expected["status"], (key, result.score, codes)
        assert result.score >= expected["min_score"] == 60
        assert result.score == expected["standalone_score"] == exp_cluster["seed_standalone_score"], (key, codes)
        assert set(codes) == set(expected["features"]) == set(exp_cluster["seed_features"]), (key, codes)
        channels_with_red.add(posts[key]["username"])
    # каждая сеть даёт затравку ad.flagged.v1 в каждом своём канале
    assert channels_with_red == set(net["channels"])


def test_b_and_c_red_comes_from_own_text(scored: dict[str, Any]) -> None:
    """Пробел аудита: раньше B = 55 и C = 45 (yellow) — red держался только на shared_promo_or_bot соседа."""
    b = {f["code"]: f for f in scored["B-w1-syn_biznes_xabar"].features}
    assert b["credit_no_warning"]["fragment"].lower().replace("е", "e") == "kredit"
    assert b["obfuscation"]["details"]["flags"]["mixed_script"]
    assert "kafolatlangan daromad" in b["promise"]["fragment"].lower()
    c = {f["code"]: f for f in scored["C-w1-syn_salomatlik"].features}
    assert c["obfuscation"]["details"]["flags"]["mixed_script"]
    assert "volaydi" in c["promise"]["fragment"]
    assert set(c["supplement_discount"]["details"]["found"]) == {"supplements", "discount"}


def test_noise_and_scenarios_do_not_seed_extra_clusters(manifest: dict[str, Any], scored: dict[str, Any]) -> None:
    noise = set(manifest["noise_channels"])
    for p in manifest["posts"]:
        if p["username"] in noise:
            assert scored[p["key"]].status != "red", (p["key"], scored[p["key"]].score)
        if p["kind"] == "noise_legal_ad":
            assert scored[p["key"]].status == "green", p["key"]
    assert scored["tz74_b"].score == 20 and scored["tz74_b"].status == "green"
    # red без соседей — только реклама сетей и сценарии в каналах сети A (не создают новых кластеров)
    red = {k for k, r in scored.items() if r.status == "red"}
    network_ads = {k for n in manifest["networks"] for k in n["ad_post_keys"]}
    network_channels = {u for n in manifest["networks"] for u in n["channels"]}
    posts = {p["key"]: p for p in manifest["posts"]}
    assert network_ads <= red
    assert all(posts[k]["username"] in network_channels for k in red)
