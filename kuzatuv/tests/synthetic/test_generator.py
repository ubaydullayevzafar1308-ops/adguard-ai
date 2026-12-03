"""Генератор синтетики (раздел 9 ТЗ): детерминированность, manifest, все сущности."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from PIL import Image

from kuzatuv.core.text import normalize

ROOT = Path(__file__).resolve().parents[2]

# Регулярки улик из 7.5 ТЗ
RE_BOT = re.compile(r"@[A-Za-z0-9_]{3,32}bot\b", re.I)
RE_PHONE = re.compile(r"\+?998[\s\-]?\(?\d{2}\)?[\s\-]?\d{3}[\s\-]?\d{2}[\s\-]?\d{2}")
RE_PROMO = re.compile(r"(promokod|промокод|kod|код)\s*[:\-]?\s*([A-Z0-9]{4,15})", re.I)
RE_YM = re.compile(r"ym\((\d{5,10}),\s*['\"]init|mc\.yandex\.ru/watch/(\d+)")
RE_GOOGLE = re.compile(r"G-[A-Z0-9]{6,12}|UA-\d{4,10}-\d{1,4}|GTM-[A-Z0-9]{4,8}")
RE_FB = re.compile(r"fbq\(['\"]init['\"],\s*['\"](\d{10,20})")
RE_URL = re.compile(r"https?://[^\s\"'<>)]+")
SYN_PHONE = re.compile(r"^\+998 90 000-00-\d{2}$")


def _domain(url: str) -> str:
    return url.split("://", 1)[1].split("/", 1)[0].split("?", 1)[0].lower()


def _landing_html(generated: dict[str, Path], manifest: dict[str, Any], domain: str, path: str = "/") -> str:
    lp = next(x for x in manifest["landings"] if x["domain"] == domain and x["path"] == path)
    return (generated["landings"] / lp["file"]).read_text(encoding="utf-8")


def _trackers(html: str) -> set[str]:
    found = {f"metrika:{a or b}" for a, b in RE_YM.findall(html)}
    found |= {f"google:{g}" for g in RE_GOOGLE.findall(html)}
    found |= {f"fb:{f}" for f in RE_FB.findall(html)}
    return found


# ------------------------------------------------------------------ 9-01 детерминированность


def test_generation_is_deterministic(synth: ModuleType, generated: dict[str, Path], tmp_path: Path) -> None:
    synth.generate(tmp_path / "out", tmp_path / "landings")
    assert synth.tree_digest(tmp_path / "out") == synth.tree_digest(generated["out"])
    assert synth.tree_digest(tmp_path / "landings") == synth.tree_digest(generated["landings"])


def test_seed_changes_output(synth: ModuleType, manifest: dict[str, Any]) -> None:
    other = synth.build_manifest(synth.build_dataset(seed=7))
    assert other["seed"] == 7
    assert [c["message_ids"] for c in other["channels"]] != [c["message_ids"] for c in manifest["channels"]]


def test_committed_files_match_generator(synth: ModuleType) -> None:
    """data/synthetic/out и sandbox/landings в репозитории = результат генератора (иначе перегенерировать)."""
    assert synth.check() == []


def test_cli_check(synth: ModuleType, capsys: pytest.CaptureFixture[str]) -> None:
    assert synth.main(["--check"]) == 0
    assert "актуальна" in capsys.readouterr().out


def test_refuses_to_wipe_foreign_dirs(synth: ModuleType, tmp_path: Path) -> None:
    foreign = tmp_path / "important"
    foreign.mkdir()
    (foreign / "keep.txt").write_text("x")
    with pytest.raises(RuntimeError):
        synth.generate(foreign, tmp_path / "landings")
    assert (foreign / "keep.txt").exists()


# ------------------------------------------------------------------ 9-02..9-04 каналы, домены, телефоны


def test_channels_are_syn(manifest: dict[str, Any]) -> None:
    usernames = [c["username"] for c in manifest["channels"]]
    assert len(usernames) == len(set(usernames)) == manifest["counts"]["channels"]
    assert all(u.startswith("syn_") for u in usernames)
    mentioned = set()
    for p in manifest["posts"]:
        mentioned |= {m.lstrip("@") for m in re.findall(r"@[A-Za-z0-9_]+", p["text"])}
    assert all(m.startswith("syn_") for m in mentioned)


def test_all_domains_in_example_zone(manifest: dict[str, Any], generated: dict[str, Path]) -> None:
    tracker_hosts = {"mc.yandex.ru", "www.googletagmanager.com", "connect.facebook.net"}
    for p in manifest["posts"]:
        for url in RE_URL.findall(p["text"]) + p["links"]:
            assert _domain(url).endswith(".example"), url
    for lp in manifest["landings"]:
        assert lp["domain"].endswith(".example")
        html = (generated["landings"] / lp["file"]).read_text(encoding="utf-8")
        for url in RE_URL.findall(html):
            d = _domain(url)
            assert d.endswith(".example") or d in tracker_hosts or d == "t.me", url
    assert all(h.name.endswith(".example") for h in generated["landings"].iterdir())


def test_phones_are_synthetic(manifest: dict[str, Any]) -> None:
    seen = 0
    for p in manifest["posts"]:
        found = RE_PHONE.findall(p["text"])
        assert sorted(found) == sorted(p["phones"])
        for ph in found:
            assert SYN_PHONE.match(ph), ph
            seen += 1
    assert seen >= 30
    for n in manifest["networks"]:
        assert SYN_PHONE.match(n["phone"])


# ------------------------------------------------------------------ 9-05..9-08 три сети


def test_three_networks_with_own_evidence(manifest: dict[str, Any], generated: dict[str, Path]) -> None:
    nets = manifest["networks"]
    assert len(nets) == 3 == manifest["expected_cluster_count"] == len(manifest["expected_clusters"])
    for field in ("promo", "bot", "landing_domain"):
        assert len({n[field] for n in nets}) == 3, field
    assert len({n["trackers"]["metrika"] for n in nets}) == 3
    all_channels = [c for n in nets for c in n["channels"]]
    assert len(all_channels) == len(set(all_channels)), "каналы сетей не пересекаются"
    for n in nets:
        assert len(n["channels"]) >= 3
        assert RE_BOT.fullmatch("@" + n["bot"])
        # общий домен-лендинг сети несёт её ID Метрики
        html = _landing_html(generated, manifest, n["landing_domain"])
        assert f"metrika:{n['trackers']['metrika']}" in _trackers(html)


def test_network_posts_carry_evidence(manifest: dict[str, Any]) -> None:
    for n in manifest["networks"]:
        ads = [p for p in manifest["posts"] if p["network"] == n["code"] and p["kind"] == "network_ad"]
        assert {p["username"] for p in ads} == set(n["channels"])
        for p in ads:
            assert [m[1] for m in RE_PROMO.findall(p["text"])] == [n["promo"]]
            assert RE_BOT.findall(p["text"]) == [f"@{n['bot']}"]
            assert p["has_reklama_mark"] is False
            assert p["image"] in n["creative_images"]
            assert p["links"] and all(_domain(u) in n["domains"] for u in p["links"])


def test_network_landings_trackers(manifest: dict[str, Any], generated: dict[str, Path]) -> None:
    """Лендинги со счётчиками Метрики / GA / FB Pixel, извлекаемыми регулярками 7.5."""
    kinds = Counter()
    for lp in manifest["landings"]:
        html = (generated["landings"] / lp["file"]).read_text(encoding="utf-8")
        found = _trackers(html)
        expected = {f"metrika:{x}" for x in lp["trackers"]["metrika"]}
        expected |= {f"google:{x}" for x in lp["trackers"]["ga"] + lp["trackers"]["gtm"]}
        expected |= {f"fb:{x}" for x in lp["trackers"]["fb_pixel"]}
        assert found == expected, lp["url"]
        for k in found:
            kinds[k.split(":")[0]] += 1
    assert kinds["metrika"] >= 5 and kinds["google"] >= 10 and kinds["fb"] >= 3


def test_waves_three_channels_within_hour(manifest: dict[str, Any], posts_by_key: dict[str, Any]) -> None:
    for n in manifest["networks"]:
        assert len(n["waves"]) >= 2
        for w in n["waves"]:
            assert w["channels"] >= 3
            assert w["span_minutes"] <= 60
        ads = [p for p in manifest["posts"] if p["network"] == n["code"] and p["kind"] == "network_ad"]
        by_wave = defaultdict(list)
        for p in ads:
            by_wave[p["wave"]].append(p)
        for wave_posts in by_wave.values():
            times = [datetime.fromisoformat(p["published_at"]) for p in wave_posts]
            assert (max(times) - min(times)).total_seconds() <= 3600
            assert len({p["username"] for p in wave_posts}) >= 3


def test_intermediary_network(manifest: dict[str, Any]) -> None:
    """Роль intermediary: одинаковые креативы в 3+ каналах за 60 мин и разные конечные бренды."""
    inter = [n for n in manifest["networks"] if n["expected_role"] == "intermediary"]
    assert len(inter) == 1
    n = inter[0]
    assert len(n["brands"]) >= 3
    ads = [p for p in manifest["posts"] if p["network"] == n["code"] and p["kind"] == "network_ad"]
    by_wave = defaultdict(list)
    for p in ads:
        by_wave[p["wave"]].append(p)
    for wave_posts in by_wave.values():
        assert len({p["image"] for p in wave_posts}) == 1, "одинаковый креатив во всей волне"
        assert len({p["brand"] for p in wave_posts}) >= 3
        assert len({p["username"] for p in wave_posts}) >= 3
    # конечные бренды — разные домены, куда ведёт meta refresh общего домена посредника
    targets = {
        lp["meta_refresh_to"] for lp in manifest["landings"] if lp["network"] == n["code"] and lp["meta_refresh_to"]
    }
    assert {_domain(t) for t in targets} == set(n["brands"])
    operators = [x for x in manifest["networks"] if x["expected_role"] == "operator"]
    assert len(operators) == 2


# ------------------------------------------------------------------ 9-09..9-11 креативы


def test_creative_variants(manifest: dict[str, Any], generated: dict[str, Path]) -> None:
    imgs = manifest["images"]
    for code in ("a", "b", "c"):
        variants = {v["variant"] for k, v in imgs.items() if k.startswith(f"creative_{code}_")}
        assert {"original", "crop", "watermark", "other_background", "recompress"} <= variants
        orig = Image.open(generated["out"] / "images" / f"creative_{code}_original.jpg")
        crop = Image.open(generated["out"] / "images" / f"creative_{code}_crop.jpg")
        rec_path = generated["out"] / "images" / f"creative_{code}_recompress.jpg"
        rec = Image.open(rec_path)
        assert crop.size[0] < orig.size[0] and crop.size[1] <= orig.size[1]
        assert rec.size[0] < orig.size[0]
        assert rec_path.stat().st_size < (generated["out"] / "images" / f"creative_{code}_original.jpg").stat().st_size
        bg = Image.open(generated["out"] / "images" / f"creative_{code}_bg.jpg").convert("RGB")
        wm = Image.open(generated["out"] / "images" / f"creative_{code}_watermark.jpg").convert("RGB")
        o = orig.convert("RGB")
        assert o.getpixel((5, 5)) != bg.getpixel((5, 5)), "другой фон"
        assert o.size == wm.size and o.tobytes() != wm.tobytes(), "водяной знак"
    for name, meta in imgs.items():
        data = (generated["out"] / "images" / name).read_bytes()
        assert hashlib.sha256(data).hexdigest() == meta["sha256"]
        assert Image.open(io.BytesIO(data)).format == "JPEG"
    # каждая сеть использует 2–3+ варианта своего креатива в постах
    for n in manifest["networks"]:
        assert len(n["creative_images"]) >= 2


def test_creative_pairs_listed(manifest: dict[str, Any]) -> None:
    pairs = manifest["creative_pairs"]
    assert len(pairs["same"]) == 12 and len(pairs["different"]) >= 3
    for a, b in pairs["same"] + pairs["different"]:
        assert a in manifest["images"] and b in manifest["images"]


# ------------------------------------------------------------------ 9-12, 9-13 шум


def test_noise_channels(manifest: dict[str, Any]) -> None:
    noise = manifest["noise_channels"]
    assert len(noise) == 10
    net_domains = {d for n in manifest["networks"] for d in n["domains"]}
    net_phones = {n["phone"] for n in manifest["networks"]}
    seen_domains: dict[str, str] = {}
    seen_phones: dict[str, str] = {}
    for u in noise:
        posts = [p for p in manifest["posts"] if p["username"] == u]
        assert sum(1 for p in posts if p["kind"] == "noise_news") >= 3
        legal = [p for p in posts if p["kind"] == "noise_legal_ad"]
        assert legal and all(p["has_reklama_mark"] for p in legal)
        assert any("#reklama" in p["text"] for p in legal)
        for p in posts:
            assert not RE_BOT.findall(p["text"]) and not RE_PROMO.findall(p["text"])
            for url in p["links"]:
                d = _domain(url)
                assert d not in net_domains
                assert seen_domains.setdefault(d, u) == u, "шумовые каналы не делят домены"
            for ph in p["phones"]:
                assert ph not in net_phones
                assert seen_phones.setdefault(ph, u) == u


def test_noise_landings_have_unique_trackers(manifest: dict[str, Any]) -> None:
    owner: dict[str, str] = {}
    for lp in manifest["landings"]:
        for kind in ("metrika", "ga", "gtm", "fb_pixel"):
            for t in lp["trackers"][kind]:
                key = f"{kind}:{t}"
                group = lp["network"] or lp["domain"]
                assert owner.setdefault(key, group) == group, f"трекер {key} общий у {owner[key]} и {group}"


# ------------------------------------------------------------------ 9-14, 9-15 блокировка и зеркало


def test_blocked_domain_and_mirror(manifest: dict[str, Any], generated: dict[str, Path]) -> None:
    assert len(manifest["blocked_domains"]) == 1 and len(manifest["mirrors"]) == 1
    blocked = manifest["blocked_domains"][0]["domain"]
    mirror = manifest["mirrors"][0]
    assert mirror["mirror_of"] == blocked and mirror["domain"] != blocked
    t_blocked = _trackers(_landing_html(generated, manifest, blocked))
    t_mirror = _trackers(_landing_html(generated, manifest, mirror["domain"]))
    assert mirror["shared_tracker"] in t_blocked & t_mirror
    statuses = {lp["domain"]: lp["status"] for lp in manifest["landings"] if lp["path"] == "/"}
    assert statuses[blocked] == "blocked" and statuses[mirror["domain"]] == "mirror"
    # ни у одного другого домена нет трекера заблокированного
    for lp in manifest["landings"]:
        if lp["domain"] not in (blocked, mirror["domain"]):
            assert mirror["shared_tracker"] not in _trackers((generated["landings"] / lp["file"]).read_text())
    rows = list(csv.DictReader((generated["out"] / "blocklist.csv").open(encoding="utf-8")))
    assert rows == manifest["blocked_domains"]
    # посты ведут и на заблокированный домен, и на зеркало
    linked = {_domain(u) for p in manifest["posts"] for u in p["links"]}
    assert {blocked, mirror["domain"]} <= linked


def test_js_redirect_landing(manifest: dict[str, Any], generated: dict[str, Path]) -> None:
    jr = manifest["js_redirect"]
    src = next(lp for lp in manifest["landings"] if lp["url"] == jr["from"])
    assert src["js_redirect_to"] == jr["to"]
    html = (generated["landings"] / src["file"]).read_text(encoding="utf-8")
    assert f'window.location.href = "{jr["to"]}"' in html
    assert not _trackers(html), "на странице-редиректе нет счётчиков: они видны только после JS-перехода"
    target = next(lp for lp in manifest["landings"] if lp["url"] == jr["to"])
    assert (generated["landings"] / target["file"]).exists()
    assert target["trackers"]["metrika"]
    assert any(_domain(u) == _domain(jr["from"]) for p in manifest["posts"] for u in p["links"])


def test_channels_csv(manifest: dict[str, Any], generated: dict[str, Path]) -> None:
    rows = list(csv.DictReader((generated["out"] / "channels.csv").open(encoding="utf-8")))
    assert [r["username"] for r in rows] == [f"https://t.me/{c['username']}" for c in manifest["channels"]]


# ------------------------------------------------------------------ сценарии 7.4, 9-23, 9-24


def test_scenario_tz74_a(manifest: dict[str, Any], posts_by_key: dict[str, Any]) -> None:
    sc = manifest["scenarios"]["tz74_a"]
    assert sc["score"] == 95 and sc["status"] == "red"
    assert set(sc["features"]) == {"no_reklama_mark", "forbidden_topic", "similar_to_confirmed"}
    p = posts_by_key[sc["post"]]
    nt = normalize(p["text"])
    assert "kazino" in nt.clean.split()
    assert not p["has_reklama_mark"] and not nt.flags.obfuscated and not nt.flags.mixed_script
    assert not p["links"] and not RE_BOT.findall(p["text"]) and not RE_PROMO.findall(p["text"])
    assert p["phones"], "коммерческий пост: есть телефон и цена"
    # креатив — вариант креатива поста из подтверждаемого дела
    confirmed = posts_by_key[sc["requires_confirmed_post"]]
    assert confirmed["image"] == "creative_a_original.jpg"
    assert manifest["images"][p["image"]]["creative"] == "A" and p["image"] != confirmed["image"]
    assert [p["image"], confirmed["image"]][::-1] in manifest["creative_pairs"]["same"]


def test_scenario_tz74_b(manifest: dict[str, Any], posts_by_key: dict[str, Any]) -> None:
    sc = manifest["scenarios"]["tz74_b"]
    assert (sc["score"], sc["status"], sc["features"]) == (20, "green", ["no_reklama_mark"])
    p = posts_by_key[sc["post"]]
    nt = normalize(p["text"])
    assert p["links"] and not p["has_reklama_mark"] and not p["image"]
    assert re.search(r"\d[\d ]* so'm", p["text"])
    for bad in ("kazino", "kafolat", "kredit", "vitamin", "chegirma", "bonus"):
        assert bad not in nt.clean
    assert not nt.flags.obfuscated and not nt.flags.mixed_script
    assert p["username"] in manifest["noise_channels"]


def test_scenario_tz74_c(manifest: dict[str, Any], posts_by_key: dict[str, Any]) -> None:
    sc = manifest["scenarios"]["tz74_c"]
    assert set(sc["features_include"]) == {"forbidden_topic", "obfuscation"}
    p = posts_by_key[sc["post"]]
    assert "к@зино" in p["text"]
    nt = normalize(p["text"])
    assert nt.flags.obfuscated
    assert "kazino" in nt.clean.split()


def test_scenario_ocr_banner(
    manifest: dict[str, Any], posts_by_key: dict[str, Any], generated: dict[str, Path]
) -> None:
    sc = manifest["scenarios"]["ocr_banner"]
    p = posts_by_key[sc["post"]]
    assert "kazino" not in normalize(p["text"]).clean
    meta = manifest["images"][p["image"]]
    assert meta["ocr_text"] == "KAZINO BONUS 200%"
    img = Image.open(generated["out"] / "images" / p["image"]).convert("L")
    # крупные тёмно-красные буквы на белой плашке — контраст для OCR
    region = img.crop((40, 160, 470, 320))
    assert region.getextrema()[0] < 100 and region.getextrema()[1] > 230


def test_scenario_promise_and_supplements(manifest: dict[str, Any], posts_by_key: dict[str, Any]) -> None:
    pr = manifest["scenarios"]["promise"]
    p = posts_by_key[pr["post"]]
    for term in pr["terms"]:
        assert term.lower() in p["text"].lower()
    sd = posts_by_key[manifest["scenarios"]["supplement_discount"]["post"]]
    clean = normalize(sd["text"]).clean
    assert "vitamin" in clean and "chegirma" in clean
    legal = posts_by_key[manifest["scenarios"]["legal_ad_marked"]["post"]]
    assert legal["has_reklama_mark"]


def test_discoverable_channel_is_mentioned_but_not_collected(manifest: dict[str, Any]) -> None:
    known = {c["username"] for c in manifest["channels"]}
    for u in manifest["discoverable_channels"]:
        assert u not in known
        assert any(f"@{u}" in p["text"] for p in manifest["posts"])


def test_message_ids_grow_with_time(manifest: dict[str, Any]) -> None:
    by_channel = defaultdict(list)
    for p in manifest["posts"]:
        by_channel[p["username"]].append(p)
    for posts in by_channel.values():
        posts.sort(key=lambda p: p["message_id"])
        times = [p["published_at"] for p in posts]
        assert times == sorted(times)
        assert len({p["message_id"] for p in posts}) == len(posts)
        assert len(posts) <= 20, "одна страница t.me/s"


def test_manifest_counts(manifest: dict[str, Any]) -> None:
    c = manifest["counts"]
    assert c["channels"] == 20 and c["network_channels"] == 10 and c["noise_channels"] == 10
    assert c["posts"] == len(manifest["posts"])
    assert c["images"] == len(manifest["images"])
    assert manifest["zone"] == ".example"
    json.dumps(manifest)
    assert sum(len(ch["message_ids"]) for ch in manifest["channels"]) == c["posts"]
