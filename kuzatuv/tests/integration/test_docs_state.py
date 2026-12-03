"""README и CHANGELOG описывают фактическое состояние OCR в образе с инференсом (7.8, раздел 0 п. 6)."""

from __future__ import annotations

from pathlib import Path

from kuzatuv.inference import ocr

ROOT = Path(__file__).resolve().parents[2]
STALE = ("OCR отключается", "в таком образе OCR отключается", "до передачи `cpu_threads`")


def _read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def test_inference_passes_cpu_threads() -> None:
    # предпосылка документации: адаптер ограничивает потоки PaddleOCR
    assert 1 <= ocr.paddle_cpu_threads() <= 8


def test_readme_and_changelog_not_stale_about_ocr() -> None:
    for name in ("README.md", "CHANGELOG.md"):
        text = _read(name)
        for phrase in STALE:
            assert phrase not in text, f"{name}: устаревшее утверждение «{phrase}»"


def test_readme_documents_ocr_threads_and_check() -> None:
    readme = _read("README.md")
    assert "KUZATUV_OCR_THREADS" in readme
    assert "check_inference.py" in readme and "--require-ocr" in readme


def test_changelog_has_round2_fixes() -> None:
    changelog = _read("CHANGELOG.md")
    assert "cpu_threads" in changelog and "UVDoc" in changelog
    assert "syn_" in changelog and "source.discovered.v1" in changelog


def test_readme_has_no_compose_run_network_flag() -> None:
    # у `docker compose run` нет флага --network; проверка без сети — через `docker run --network none`
    for line in _read("README.md").splitlines():
        assert not ("docker compose run" in line and "--network" in line), line
