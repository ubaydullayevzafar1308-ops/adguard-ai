"""OCR: выбор движка Xattot → PaddleOCR → пустой список + WARNING; адаптеры на подменённых движках."""

from __future__ import annotations

import json
import logging
import sys
import types
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from kuzatuv.core.ports import OCR, OcrWord
from kuzatuv.inference import ocr as ocr_mod
from kuzatuv.inference import service

pytestmark = pytest.mark.usefixtures("clean_ocr_env")

CHARSET = list("abcdefghijklmnopqrstuvwxyz0123456789")


def _image_bytes(png_bytes, size=(320, 96)) -> bytes:  # type: ignore[no-untyped-def]
    return png_bytes(Image.new("RGB", size, (255, 255, 255)))


# ---------------------------------------------------------------- деградация


def test_no_engines_returns_empty_list_and_warns(caplog, png_bytes) -> None:  # type: ignore[no-untyped-def]
    caplog.set_level(logging.DEBUG, logger="kuzatuv.inference")
    words = service.ocr(_image_bytes(png_bytes))
    assert words == []
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING and "OCR недоступен" in r.getMessage()]
    assert len(warnings) == 1
    # повторный вызов — снова [], без повторного WARNING (не засоряем лог на каждой картинке)
    caplog.clear()
    assert service.ocr(_image_bytes(png_bytes)) == []
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert service.model_info()["ocr"].name == "none"
    assert service.available()["ocr"] is False


def test_backend_none_by_env(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("KUZATUV_OCR_BACKEND", "none")
    backend = ocr_mod.select_ocr_backend()
    assert backend.name == "none"


def test_ocr_port_is_implemented() -> None:
    assert isinstance(service.get_ocr(), OCR)


# ---------------------------------------------------------------- Xattot (ONNX) на подменённых сессиях


class _Input:
    def __init__(self, name: str, shape: list[object]) -> None:
        self.name = name
        self.shape = shape


class FakeDet:
    """Детектор: карта вероятностей с одним прямоугольником текста (в координатах входа модели)."""

    def __init__(self, rect: tuple[int, int, int, int]) -> None:
        self.rect = rect
        self.calls: list[tuple[int, ...]] = []

    def get_inputs(self) -> list[_Input]:
        return [_Input("x", [1, 3, "h", "w"])]

    def run(self, _outputs, feeds):  # type: ignore[no-untyped-def]
        x = feeds["x"]
        self.calls.append(x.shape)
        _, _, h, w = x.shape
        prob = np.zeros((1, 1, h, w), dtype=np.float32)
        x0, y0, x1, y1 = self.rect
        prob[0, 0, y0:y1, x0:x1] = 0.9
        prob[0, 0, 0:2, 0:2] = 0.95  # шум размером 2×2 — должен быть отброшен
        return [prob]


class FakeRec:
    """Распознаватель: CTC-логиты, в которых закодирована строка ``text`` (символ на каждом 3-м шаге)."""

    def __init__(self, text: str, steps: int = 80, logits: bool = False) -> None:
        self.text = text
        self.steps = steps
        self.logits = logits
        self.calls: list[tuple[int, ...]] = []

    def get_inputs(self) -> list[_Input]:
        return [_Input("x", [1, 3, 48, 320])]

    def run(self, _outputs, feeds):  # type: ignore[no-untyped-def]
        x = feeds["x"]
        self.calls.append(x.shape)
        charset = ["<blank>", *CHARSET, " "]
        probs = np.full((1, self.steps, len(charset)), 0.001, dtype=np.float32)
        probs[0, :, 0] = 1.0  # blank по умолчанию
        for i, ch in enumerate(self.text):
            t = 4 + i * 3
            probs[0, t, :] = 0.001
            probs[0, t, charset.index(ch)] = 1.0
        probs /= probs.sum(axis=2, keepdims=True)
        if self.logits:
            return [np.log(probs) * 3.0]  # не вероятности: адаптер сам применит softmax
        return [probs]


def _xattot_dir(tmp_path: Path, version: str | None = "test-1") -> Path:
    d = tmp_path / "xattot"
    d.mkdir()
    (d / "det.onnx").write_bytes(b"fake-det")
    (d / "rec.onnx").write_bytes(b"fake-rec")
    (d / "dict.txt").write_text("\n".join(CHARSET) + "\n", encoding="utf-8")
    meta = {"name": "xattot", "use_space_char": True}
    if version:
        meta["version"] = version
    (d / "xattot.json").write_text(json.dumps(meta), encoding="utf-8")
    return d


def _factory(det: FakeDet, rec: FakeRec):  # type: ignore[no-untyped-def]
    return lambda path: det if path.endswith("det.onnx") else rec


@pytest.mark.parametrize("logits", [False, True])
def test_xattot_reads_words_with_bbox(tmp_path, png_bytes, logits) -> None:  # type: ignore[no-untyped-def]
    det, rec = FakeDet((40, 30, 280, 66)), FakeRec("kazino bonus", logits=logits)
    engine = ocr_mod.XattotOnnxOCR(_xattot_dir(tmp_path), session_factory=_factory(det, rec))
    words = engine.read(_image_bytes(png_bytes))

    assert [w.text for w in words] == ["kazino", "bonus"]
    assert all(isinstance(w, OcrWord) for w in words)
    assert all(0.9 <= w.confidence <= 1.0 for w in words)
    assert all((w.model, w.version) == ("xattot", "test-1") for w in words)
    assert words[0].word == "kazino"
    kaz, bon = words[0].bbox, words[1].bbox
    # рамка строки — вокруг прямоугольника детектора (с расширением unclip), в пикселях исходной картинки
    assert kaz[1] == bon[1] and kaz[3] == bon[3]
    assert kaz[1] <= 30 and kaz[3] >= 66 and 0 <= kaz[1] and kaz[3] <= 96
    # слова идут слева направо и не пересекаются
    assert kaz[0] < kaz[2] <= bon[0] < bon[2] <= 320
    # вход детектора — кратен 32, распознавателя — 1×3×48×320
    assert det.calls[0][2] % 32 == 0 and det.calls[0][3] % 32 == 0
    assert rec.calls == [(1, 3, 48, 320)]
    assert words[0].to_dict()["word"] == "kazino"


def test_xattot_scales_bbox_to_original_image(tmp_path, png_bytes) -> None:  # type: ignore[no-untyped-def]
    # 1920×480 → 960×240 → кратно 32: 960×256; рамка должна вернуться в исходный масштаб
    det, rec = FakeDet((100, 100, 800, 160)), FakeRec("promo")
    engine = ocr_mod.XattotOnnxOCR(_xattot_dir(tmp_path), session_factory=_factory(det, rec))
    words = engine.read(_image_bytes(png_bytes, size=(1920, 480)))
    assert det.calls[0][2:] == (256, 960)
    assert [w.text for w in words] == ["promo"]
    x0, y0, x1, y1 = words[0].bbox
    assert y0 < 100 * 480 / 256 < y1 and x1 <= 1920
    assert x0 >= 0 and y1 <= 480


def test_xattot_version_from_model_hash_when_no_meta(tmp_path) -> None:  # type: ignore[no-untyped-def]
    engine = ocr_mod.XattotOnnxOCR(
        _xattot_dir(tmp_path, version=None), session_factory=_factory(FakeDet((0, 0, 1, 1)), FakeRec(""))
    )
    assert engine.model_info().version.startswith("rec-sha256:")


def test_xattot_missing_files_raise(tmp_path) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(FileNotFoundError):
        ocr_mod.XattotOnnxOCR(tmp_path)


def test_select_prefers_xattot_when_models_present(monkeypatch, tmp_path, png_bytes) -> None:  # type: ignore[no-untyped-def]
    d = _xattot_dir(tmp_path)
    monkeypatch.setenv("XATTOT_MODEL_DIR", str(d))
    monkeypatch.setattr(ocr_mod, "_onnxruntime_installed", lambda: True)
    monkeypatch.setattr(ocr_mod, "_default_session_factory", _factory(FakeDet((40, 30, 280, 66)), FakeRec("ok")))
    _install_fake_paddle(monkeypatch, api="2")  # PaddleOCR тоже есть — но Xattot приоритетнее
    assert service.model_info()["ocr"].name == "xattot"
    assert [w.text for w in service.ocr(_image_bytes(png_bytes))] == ["ok"]


def test_select_falls_back_to_paddle_when_xattot_broken(monkeypatch, tmp_path) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("XATTOT_MODEL_DIR", str(_xattot_dir(tmp_path)))
    monkeypatch.setattr(ocr_mod, "_onnxruntime_installed", lambda: True)

    def broken(path: str) -> None:
        raise RuntimeError("битая модель")

    monkeypatch.setattr(ocr_mod, "_default_session_factory", broken)
    _install_fake_paddle(monkeypatch, api="2")
    assert ocr_mod.select_ocr_backend().name == "paddleocr"


def test_select_falls_back_to_paddle_without_xattot(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    _install_fake_paddle(monkeypatch, api="3")
    backend = ocr_mod.select_ocr_backend()
    assert backend.name == "paddleocr"
    assert backend.model_info().extra["lang"] == "ru"


def test_select_without_onnxruntime_skips_xattot(monkeypatch, tmp_path) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("XATTOT_MODEL_DIR", str(_xattot_dir(tmp_path)))
    monkeypatch.setattr(ocr_mod, "_onnxruntime_installed", lambda: False)
    backend = ocr_mod.select_ocr_backend()
    assert backend.name == "none"
    assert "onnxruntime" in backend.model_info().extra["reason"]


# ---------------------------------------------------------------- PaddleOCR на подменённом пакете


def _install_fake_paddle(monkeypatch, api: str) -> list[dict[str, object]]:  # type: ignore[no-untyped-def]
    inits: list[dict[str, object]] = []

    class PaddleOCR2:
        def __init__(self, **kwargs: object) -> None:
            inits.append(kwargs)

        def ocr(self, arr, cls=False):  # type: ignore[no-untyped-def]
            assert arr.ndim == 3 and arr.shape[2] == 3
            return [
                [
                    [[[10, 20], [110, 20], [110, 40], [10, 40]], ("Kazino bonus", 0.93)],
                    [[[10, 60], [70, 60], [70, 80], [10, 80]], ("SYN1", 0.88)],
                ]
            ]

    class PaddleOCR3:
        def __init__(self, **kwargs: object) -> None:
            if "show_log" in kwargs:  # в 3.x параметра show_log нет
                raise ValueError("Unknown argument: show_log")
            if kwargs.get("lang") == "cyrillic":  # как paddleocr 3.7.0
                raise ValueError("No models are available for lang='cyrillic' and ocr_version=None.")
            inits.append(kwargs)

        def predict(self, arr):  # type: ignore[no-untyped-def]
            return [
                {
                    "rec_texts": ["Kazino bonus", "SYN1"],
                    "rec_scores": [0.93, 0.88],
                    "rec_boxes": np.array([[10, 20, 110, 40], [10, 60, 70, 80]]),
                }
            ]

    module = types.ModuleType("paddleocr")
    module.PaddleOCR = PaddleOCR2 if api == "2" else PaddleOCR3  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "paddleocr", module)
    monkeypatch.setattr(ocr_mod, "_paddle_installed", lambda: True)
    return inits


@pytest.mark.parametrize("api", ["2", "3"])
def test_paddle_adapter_splits_lines_into_words(monkeypatch, png_bytes, api) -> None:  # type: ignore[no-untyped-def]
    inits = _install_fake_paddle(monkeypatch, api)
    engine = ocr_mod.PaddleOCRBackend()
    words = engine.read(_image_bytes(png_bytes))
    assert inits and inits[0]["lang"] == "ru"
    assert [w.text for w in words] == ["Kazino", "bonus", "SYN1"]
    kazino, bonus, syn = words
    assert kazino.bbox == (10, 20, 60, 40)  # 6 из 12 символов строки шириной 100
    assert bonus.bbox[0] >= kazino.bbox[2] and bonus.bbox[2] == 110
    assert syn.bbox == (10, 60, 70, 80)
    assert kazino.confidence == pytest.approx(0.93)
    assert kazino.model == "paddleocr"


def _real_kwargs(inits: list[dict[str, object]]) -> dict[str, object]:
    assert len(inits) == 1, inits
    return inits[0]


def test_paddle3_disables_doc_unwarping_and_limits_threads(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """7.8-18/7.8-17: без UVDoc (рамки в пикселях исходной картинки) и cpu_threads ≤ 8 (иначе SIGSEGV в Docker)."""
    inits = _install_fake_paddle(monkeypatch, api="3")
    monkeypatch.setattr(ocr_mod.os, "cpu_count", lambda: 16)
    engine = ocr_mod.PaddleOCRBackend()
    kw = _real_kwargs(inits)
    assert kw["use_doc_orientation_classify"] is False
    assert kw["use_doc_unwarping"] is False
    assert kw["use_textline_orientation"] is False
    assert kw["device"] == "cpu"
    assert kw["cpu_threads"] == 8
    assert engine.model_info().extra == {"lang": "ru", "cpu_threads": 8}


@pytest.mark.parametrize(("cores", "expected"), [(None, 1), (1, 1), (4, 4), (8, 8), (10, 8), (64, 8)])
def test_paddle_cpu_threads_default(monkeypatch, cores, expected) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(ocr_mod.os, "cpu_count", lambda: cores)
    assert ocr_mod.paddle_cpu_threads() == expected


@pytest.mark.parametrize("api", ["2", "3"])
def test_paddle_cpu_threads_env_override(monkeypatch, api) -> None:  # type: ignore[no-untyped-def]
    inits = _install_fake_paddle(monkeypatch, api=api)
    monkeypatch.setattr(ocr_mod.os, "cpu_count", lambda: 8)
    monkeypatch.setenv("KUZATUV_OCR_THREADS", "3")
    ocr_mod.PaddleOCRBackend()
    assert _real_kwargs(inits)["cpu_threads"] == 3


@pytest.mark.parametrize(("raw", "expected"), [("0", 1), ("-5", 1), ("abc", 4), ("  ", 4), ("2", 2), ("10", 4)])
def test_paddle_cpu_threads_env_values(monkeypatch, raw, expected) -> None:  # type: ignore[no-untyped-def]
    """Не число — умолчание; меньше 1 — 1; больше числа ядер — число ядер (10 потоков на 8 ядрах — SIGSEGV)."""
    monkeypatch.setattr(ocr_mod.os, "cpu_count", lambda: 4)
    monkeypatch.setenv("KUZATUV_OCR_THREADS", raw)
    assert ocr_mod.paddle_cpu_threads() == expected


@pytest.mark.parametrize(
    ("omp", "explicit", "expected"),
    [("1", None, 1), ("4", None, 4), ("16", None, 8), ("4", "6", 4), ("2", "1", 1), ("0", None, 8), ("x", None, 8)],
)
def test_paddle_cpu_threads_capped_by_omp(monkeypatch, omp, explicit, expected) -> None:  # type: ignore[no-untyped-def]
    """cpu_threads > OMP_NUM_THREADS тоже роняет paddle (дочерний процесс наследует OMP_NUM_THREADS=1)."""
    monkeypatch.setattr(ocr_mod.os, "cpu_count", lambda: 8)
    monkeypatch.setenv("OMP_NUM_THREADS", omp)
    if explicit is not None:
        monkeypatch.setenv("KUZATUV_OCR_THREADS", explicit)
    assert ocr_mod.paddle_cpu_threads() == expected


def test_paddle_explicit_threads_argument(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    inits = _install_fake_paddle(monkeypatch, api="3")
    assert ocr_mod.PaddleOCRBackend(cpu_threads=2).model_info().extra["cpu_threads"] == 2
    assert _real_kwargs(inits)["cpu_threads"] == 2


def test_paddle2_gets_threads_too(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    inits = _install_fake_paddle(monkeypatch, api="2")
    monkeypatch.setattr(ocr_mod.os, "cpu_count", lambda: 12)
    ocr_mod.PaddleOCRBackend()
    kw = _real_kwargs(inits)
    assert kw["cpu_threads"] == 8 and kw["show_log"] is False and kw["use_angle_cls"] is False


def test_paddle3_maps_cyrillic_to_ru(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """7.8-19: старое значение KUZATUV_PADDLE_LANG=cyrillic в paddleocr 3.x переводится в ru."""
    inits = _install_fake_paddle(monkeypatch, api="3")
    monkeypatch.setenv("KUZATUV_PADDLE_LANG", "cyrillic")
    engine = ocr_mod.PaddleOCRBackend()
    assert _real_kwargs(inits)["lang"] == "ru"
    assert engine.lang == "ru"


def test_paddle2_keeps_cyrillic(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    inits = _install_fake_paddle(monkeypatch, api="2")
    assert ocr_mod.PaddleOCRBackend(lang="cyrillic").lang == "cyrillic"
    assert _real_kwargs(inits)["lang"] == "cyrillic"


def test_paddle_unknown_lang_error_has_reason(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    class Broken:
        def __init__(self, **kwargs: object) -> None:
            raise ValueError(f"No models are available for lang={kwargs.get('lang')!r}")

    module = types.ModuleType("paddleocr")
    module.PaddleOCR = Broken  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "paddleocr", module)
    monkeypatch.setattr(ocr_mod, "_paddle_installed", lambda: True)
    monkeypatch.setenv("KUZATUV_PADDLE_LANG", "klingon")
    with pytest.raises(RuntimeError, match="No models are available for lang='klingon'"):
        ocr_mod.PaddleOCRBackend()
    backend = ocr_mod.select_ocr_backend()
    assert backend.name == "none"
    reason = backend.model_info().extra["reason"]
    assert "paddle: ошибка загрузки" in reason and "No models are available for lang='klingon'" in reason


def test_invalid_image_raises_value_error(monkeypatch, tmp_path) -> None:  # type: ignore[no-untyped-def]
    engine = ocr_mod.XattotOnnxOCR(_xattot_dir(tmp_path), session_factory=_factory(FakeDet((0, 0, 1, 1)), FakeRec("")))
    with pytest.raises(ValueError, match="изображение"):
        engine.read(b"not an image")
