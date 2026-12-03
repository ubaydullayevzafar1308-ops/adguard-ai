"""Статический сервер синтетических лендингов песочницы."""

from __future__ import annotations

from pathlib import Path

from sandbox_service.landings import LandingStore


def test_resolve_index_and_query(landings_dir: Path) -> None:
    store = LandingStore(landings_dir)
    page = store.get("https://go.fastprofit.example/?utm_source=syn_kripto_uz&aff=syn101")
    assert page is not None
    assert page.content_type.startswith("text/html")
    body = page.body.decode()
    assert 'window.location.href = "https://fastprofit.example/start/"' in body
    assert "Content-Disposition" not in page.headers


def test_resolve_without_trailing_slash(landings_dir: Path) -> None:
    store = LandingStore(landings_dir)
    with_slash = store.get("https://fastprofit.example/start/")
    without = store.get("https://fastprofit.example/start")
    assert with_slash is not None and without is not None
    assert with_slash.path == without.path
    assert b"ym(97340218" in with_slash.body


def test_unknown_host_and_path(landings_dir: Path) -> None:
    store = LandingStore(landings_dir)
    assert store.get("https://unknown-host.example/") is None
    assert store.get("https://fastprofit.example/nope/") is None


def test_path_traversal_rejected(landings_dir: Path, tmp_path: Path) -> None:
    store = LandingStore(landings_dir)
    assert store.resolve("fastprofit.example", "/../luckyspin.example/index.html") is None
    assert store.resolve("fastprofit.example", "/%2e%2e/%2e%2e/README.md") is None
    assert store.resolve("..", "/") is None
    assert store.resolve("a/b", "/") is None
    # симлинк наружу не отдаётся
    root = tmp_path / "landings"
    (root / "evil.example").mkdir(parents=True)
    secret = tmp_path / "secret.txt"
    secret.write_text("secret")
    (root / "evil.example" / "index.html").symlink_to(secret)
    assert LandingStore(root).get("https://evil.example/") is None


def test_non_html_served_as_attachment(landings_dir: Path) -> None:
    store = LandingStore(landings_dir)
    pdf = store.get("https://fastprofit.example/files/shartnoma.pdf")
    assert pdf is not None
    assert pdf.content_type == "application/pdf"
    assert pdf.headers["Content-Disposition"].startswith("attachment")


def test_hosts_listing(landings_dir: Path) -> None:
    hosts = LandingStore(landings_dir).hosts()
    for host in ("luckyspin.example", "luckyspin-win.example", "go.fastprofit.example", "adhub.example"):
        assert host in hosts
    assert all(h.endswith(".example") for h in hosts)
    assert LandingStore(landings_dir / "missing").hosts() == []
