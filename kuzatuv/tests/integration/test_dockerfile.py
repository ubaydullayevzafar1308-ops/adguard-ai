"""Dockerfile собирается из чистого клона: каталог data/ не обязателен (раздел 4, 0-12)."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _instructions() -> list[str]:
    text = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    joined = re.sub(r"\\\n", " ", text)
    return [ln.strip() for ln in joined.splitlines() if ln.strip() and not ln.strip().startswith("#")]


def test_no_mandatory_copy_of_data_dir() -> None:
    # COPY data ... падает, если data/ нет в контексте (в git пустые каталоги не попадают)
    bad = [i for i in _instructions() if re.match(r"^(COPY|ADD)\s+(\S+\s+)*\.?/?data/?\s", i, re.I)]
    assert not bad, f"обязательное копирование data/ ломает сборку из чистого клона: {bad}"


def test_data_copied_optionally_via_bind_mount() -> None:
    runs = [i for i in _instructions() if i.startswith("RUN") and "/ctx/data" in i]
    assert runs, "data/ должен копироваться в образ (сиды, синтетика), если он есть"
    assert "--mount=type=bind" in runs[0] and "if [ -d /ctx/data ]" in runs[0]
    assert "mkdir -p data/seeds data/synthetic" in runs[0]


def test_data_seeds_tracked_by_git() -> None:
    assert (ROOT / "data" / "seeds" / ".gitkeep").is_file(), "data/seeds/ должен попадать в git (раздел 4)"


def test_dockerignore_keeps_blobs_out_of_bind_mount() -> None:
    lines = (ROOT / ".dockerignore").read_text(encoding="utf-8").split()
    assert "data/blobs" in lines and ".env" in lines


# ---------------------------------------------------------------- образ с инференсом (7.8)


def _index(instrs: list[str], pred) -> int:  # type: ignore[no-untyped-def]
    for i, ins in enumerate(instrs):
        if pred(ins):
            return i
    raise AssertionError("инструкция не найдена")


def test_ml_build_has_compiler_only_while_installing_deps() -> None:
    instrs = _instructions()
    i = _index(instrs, lambda s: s.startswith("RUN") and "--no-install-project" in s)
    run = instrs[i]
    assert "build-essential" in run, "pdqhash на linux/arm64 собирается из исходников — нужен g++"
    assert run.index("apt-get install") < run.index("uv sync") < run.index("apt-get purge")
    assert "--extra ml --extra ocr" in run


def test_ml_extras_include_ocr_engine() -> None:
    import tomllib

    extras = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["optional-dependencies"]
    names = {re.split(r"[<>=!~\[ ;]", dep, maxsplit=1)[0].lower() for dep in extras["ocr"]}
    assert {"paddleocr", "paddlepaddle"} <= names  # раздел 3: запасной OCR — PaddleOCR
    assert {"torch", "open_clip_torch", "onnxruntime", "pdqhash"} <= {
        re.split(r"[<>=!~\[ ;]", d, maxsplit=1)[0].lower() for d in extras["ml"]
    }


def test_weights_downloaded_to_shared_dir_before_user_switch() -> None:
    instrs = _instructions()
    env_i = _index(instrs, lambda s: s.startswith("ENV") and "HF_HOME=/opt/models/hf" in s)
    env = instrs[env_i]
    assert "XATTOT_MODEL_DIR=/opt/models/xattot" in env and "PADDLE_PDX_CACHE_HOME=/opt/models/paddlex" in env
    dl_i = _index(instrs, lambda s: s.startswith("RUN") and "kuzatuv.inference.download_weights" in s)
    dl = instrs[dl_i]
    assert env_i < dl_i, "кэш весов должен быть задан до загрузки (иначе веса уйдут в /root/.cache)"
    assert "--check" in dl and "chmod -R a+rX /opt/models" in dl  # права в том же слое, что и веса
    assert "scripts/check_inference.py" in dl and "--require-ocr" in dl  # реальный OCR/CLIP/PDQ при сборке
    offline_i = _index(instrs, lambda s: s.startswith("ENV") and "HF_HUB_OFFLINE=1" in s)
    user_i = _index(instrs, lambda s: s.startswith("USER"))
    assert dl_i < offline_i < user_i
    assert instrs[user_i] == "USER kuzatuv"
    for arg in ("XATTOT_MODEL_URL", "XATTOT_MODEL_SHA256"):
        assert any(s.startswith(f"ARG {arg}") for s in instrs), arg
