"""OCR (7.8, M9): Xattot (ONNX, CPU) → PaddleOCR → пустой список с предупреждением.

Выбор движка — за портом ``core.ports.OCR`` (``read(image) -> list[OcrWord]``):

* ``XattotOnnxOCR`` — модели Xattot в формате ONNX, исполняются ``onnxruntime`` на CPU. Каталог моделей —
  ``XATTOT_MODEL_DIR`` (по умолчанию ``/opt/models/xattot``): ``det.onnx`` (детектор текста, карта вероятностей
  в стиле DBNet, выход ``[1, 1, H, W]``), ``rec.onnx`` (распознаватель строки с CTC, выход ``[1, T, C]``),
  ``dict.txt`` (алфавит, один символ на строку; индекс 0 — CTC blank) и необязательный ``xattot.json``
  (``name``, ``version``, ``det_limit_side``, ``rec_height``, ``rec_width``, ``use_space_char``, пороги).
* ``PaddleOCRBackend`` — запасной: пакет ``paddleocr`` (API 2.x ``ocr()`` и 3.x ``predict()``); строки
  разбиваются на слова, рамка слова — пропорционально позиции символов в строке.
* ``NullOCR`` — ни одного движка нет: ``[]`` и WARNING в лог (один раз на процесс).

Движок выбирается один раз на процесс (``get_ocr()``); ``KUZATUV_OCR_BACKEND`` = ``auto`` (по умолчанию) |
``xattot`` | ``paddle`` | ``none``.

# TODO(вопрос): публичного пакета Xattot нет (PyPI: 404); адаптер рассчитан на экспорт в ONNX в формате
# PP-OCR (DB-детектор + CTC-распознаватель). Если у Xattot другой формат входов/выходов — поправить
# ``XattotOnnxOCR._detect``/``_recognize`` под него.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import threading
import warnings
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

import numpy as np
from PIL import Image

from ._common import load_image, package_version
from .schemas import ModelInfo, OcrWordResult

log = logging.getLogger(__name__)

__all__ = [
    "NullOCR",
    "OcrBackend",
    "PaddleOCRBackend",
    "XattotOnnxOCR",
    "get_ocr",
    "ocr_model_info",
    "reset_ocr",
    "select_ocr_backend",
    "xattot_model_dir",
]

DEFAULT_XATTOT_DIR = "/opt/models/xattot"
XATTOT_FILES = ("det.onnx", "rec.onnx", "dict.txt")


class OcrBackend(Protocol):
    name: str

    def read(self, image: bytes | Image.Image) -> list[OcrWordResult]: ...

    def model_info(self) -> ModelInfo: ...


# ================================================================ Xattot (ONNX)


def xattot_model_dir() -> Path:
    return Path(os.environ.get("XATTOT_MODEL_DIR") or DEFAULT_XATTOT_DIR)


def xattot_files_present(model_dir: Path) -> bool:
    return all((model_dir / name).is_file() for name in XATTOT_FILES)


def _default_session_factory(path: str) -> Any:
    import onnxruntime as ort

    opts = ort.SessionOptions()
    opts.log_severity_level = 3
    return ort.InferenceSession(path, sess_options=opts, providers=["CPUExecutionProvider"])


def _softmax(x: np.ndarray, axis: int = -1) -> np.ndarray:
    e = np.exp(x - x.max(axis=axis, keepdims=True))
    return e / e.sum(axis=axis, keepdims=True)


class XattotOnnxOCR:
    """OCR на моделях Xattot (ONNX, CPU): детекция строк → распознавание CTC → слова с рамками."""

    name = "xattot"

    def __init__(
        self,
        model_dir: str | Path | None = None,
        *,
        session_factory: Callable[[str], Any] | None = None,
    ) -> None:
        self.model_dir = Path(model_dir) if model_dir is not None else xattot_model_dir()
        if not xattot_files_present(self.model_dir):
            raise FileNotFoundError(f"Модели Xattot не найдены в {self.model_dir} (нужны {', '.join(XATTOT_FILES)})")
        meta_path = self.model_dir / "xattot.json"
        self.meta: dict[str, Any] = json.loads(meta_path.read_text("utf-8")) if meta_path.is_file() else {}
        self.det_limit_side = int(self.meta.get("det_limit_side", 960))
        self.det_thresh = float(self.meta.get("det_thresh", 0.3))
        self.box_thresh = float(self.meta.get("box_thresh", 0.6))
        self.unclip_ratio = float(self.meta.get("unclip_ratio", 1.5))
        self.rec_height = int(self.meta.get("rec_height", 48))
        self.rec_width = int(self.meta.get("rec_width", 320))
        self.min_confidence = float(self.meta.get("min_confidence", 0.3))
        self.mean = np.array(self.meta.get("det_mean", [0.485, 0.456, 0.406]), dtype=np.float32)
        self.std = np.array(self.meta.get("det_std", [0.229, 0.224, 0.225]), dtype=np.float32)
        chars = [line.rstrip("\r\n") for line in (self.model_dir / "dict.txt").read_text("utf-8").splitlines()]
        chars = [c for c in chars if c != ""]
        if bool(self.meta.get("use_space_char", True)):
            chars.append(" ")
        self.charset = ["<blank>", *chars]
        factory = session_factory or _default_session_factory
        self._det = factory(str(self.model_dir / "det.onnx"))
        self._rec = factory(str(self.model_dir / "rec.onnx"))
        self._det_input = self._det.get_inputs()[0].name
        rec_input = self._rec.get_inputs()[0]
        self._rec_input = rec_input.name
        shape = list(getattr(rec_input, "shape", []) or [])
        # фиксированная ширина входа распознавателя (если модель экспортирована со статической формой)
        self._rec_fixed_width = shape[3] if len(shape) == 4 and isinstance(shape[3], int) and shape[3] > 0 else None
        if len(shape) == 4 and isinstance(shape[2], int) and shape[2] > 0:
            self.rec_height = shape[2]
        self._lock = threading.Lock()
        self._info: ModelInfo | None = None

    # ------------------------------------------------------------ сведения о модели
    def model_info(self) -> ModelInfo:
        if self._info is None:
            version = self.meta.get("version")
            if not version:
                digest = hashlib.sha256((self.model_dir / "rec.onnx").read_bytes()).hexdigest()[:12]
                version = f"rec-sha256:{digest}"
            self._info = ModelInfo(
                name=str(self.meta.get("name", "xattot")),
                version=str(version),
                extra={"runtime": f"onnxruntime-{package_version('onnxruntime')}", "device": "cpu"},
            )
        return self._info

    # ------------------------------------------------------------ детекция
    def _detect(self, img: Image.Image) -> list[tuple[int, int, int, int]]:
        from scipy import ndimage

        w, h = img.size
        scale = min(1.0, self.det_limit_side / max(w, h))
        rw = max(32, int(round(w * scale / 32)) * 32)
        rh = max(32, int(round(h * scale / 32)) * 32)
        resized = img.resize((rw, rh), Image.Resampling.BILINEAR)
        x = (np.asarray(resized, dtype=np.float32) / 255.0 - self.mean) / self.std
        x = np.ascontiguousarray(x.transpose(2, 0, 1)[None, ...], dtype=np.float32)
        out = np.asarray(self._det.run(None, {self._det_input: x})[0], dtype=np.float32)
        prob = out.reshape(out.shape[-2], out.shape[-1])
        ph, pw = prob.shape
        labels, count = ndimage.label(prob > self.det_thresh)
        boxes: list[tuple[int, int, int, int]] = []
        for index, region in enumerate(ndimage.find_objects(labels), start=1):
            if region is None:
                continue
            ys, xs = region
            bw, bh = xs.stop - xs.start, ys.stop - ys.start
            if min(bw, bh) < 3:
                continue
            mask = labels[region] == index
            if float(prob[region][mask].mean()) < self.box_thresh:
                continue
            # «unclip» DBNet для прямоугольника: расширение на area * ratio / perimeter
            d = bw * bh * self.unclip_ratio / (2.0 * (bw + bh))
            x0, x1 = max(0.0, xs.start - d), min(float(pw), xs.stop + d)
            y0, y1 = max(0.0, ys.start - d), min(float(ph), ys.stop + d)
            sx, sy = w / pw, h / ph
            box = (int(x0 * sx), int(y0 * sy), min(w, int(math.ceil(x1 * sx))), min(h, int(math.ceil(y1 * sy))))
            if box[2] - box[0] >= 2 and box[3] - box[1] >= 2:
                boxes.append(box)
        # порядок чтения: сверху вниз, затем слева направо (строки с близким верхом — одна строка)
        line_h = max((b[3] - b[1] for b in boxes), default=1)
        boxes.sort(key=lambda b: (round(b[1] / max(1, line_h / 2)), b[0]))
        return boxes

    # ------------------------------------------------------------ распознавание
    def _recognize(self, img: Image.Image, box: tuple[int, int, int, int]) -> list[OcrWordResult]:
        x0, y0, x1, y1 = box
        crop = img.crop(box)
        cw, ch = crop.size
        target_w = max(1, int(math.ceil(self.rec_height * cw / ch)))
        max_w = self._rec_fixed_width or max(self.rec_width, target_w)
        new_w = min(target_w, max_w)
        resized = crop.resize((new_w, self.rec_height), Image.Resampling.BILINEAR)
        arr = (np.asarray(resized, dtype=np.float32) / 255.0 - 0.5) / 0.5
        padded_w = self._rec_fixed_width or new_w
        batch = np.zeros((1, 3, self.rec_height, padded_w), dtype=np.float32)
        batch[0, :, :, :new_w] = arr.transpose(2, 0, 1)
        out = np.asarray(self._rec.run(None, {self._rec_input: batch})[0], dtype=np.float32)
        probs = out.reshape(out.shape[-2], out.shape[-1])
        if not np.allclose(probs.sum(axis=1), 1.0, atol=1e-3) or probs.min() < 0:
            probs = _softmax(probs, axis=1)
        steps = probs.shape[0]
        idx = probs.argmax(axis=1)
        conf = probs.max(axis=1)
        # CTC greedy: схлопнуть повторы, убрать blank (0); запомнить шаг каждого символа
        decoded: list[tuple[str, float, int]] = []
        prev = -1
        for t in range(steps):
            k = int(idx[t])
            if k != prev and k != 0 and k < len(self.charset):
                decoded.append((self.charset[k], float(conf[t]), t))
            prev = k
        step_px = padded_w / steps  # ширина одного шага CTC в пикселях входа распознавателя
        to_crop = cw / new_w  # пиксели входа → пиксели вырезанной строки

        words: list[OcrWordResult] = []
        info = self.model_info()
        current: list[tuple[str, float, int]] = []

        def flush() -> None:
            if not current:
                return
            text = "".join(c for c, _, _ in current)
            confidence = float(np.mean([p for _, p, _ in current]))
            left = current[0][2] * step_px * to_crop
            right = (current[-1][2] + 1) * step_px * to_crop
            bx0 = x0 + max(0, int(left))
            bx1 = x0 + min(cw, int(math.ceil(right)))
            if confidence >= self.min_confidence and bx1 > bx0:
                words.append(
                    OcrWordResult(
                        text=text,
                        confidence=round(confidence, 4),
                        bbox=(bx0, y0, bx1, y1),
                        model=info.name,
                        version=info.version,
                    )
                )
            current.clear()

        for item in decoded:
            if item[0].isspace():
                flush()
            else:
                current.append(item)
        flush()
        return words

    def read(self, image: bytes | Image.Image) -> list[OcrWordResult]:
        img = load_image(image)
        with self._lock:  # onnxruntime-сессии потокобезопасны, но держим порядок и память предсказуемыми
            words: list[OcrWordResult] = []
            for box in self._detect(img):
                words.extend(self._recognize(img, box))
            return words


# ================================================================ PaddleOCR (запасной)


def _split_line(text: str, score: float, box: tuple[int, int, int, int], info: ModelInfo) -> list[OcrWordResult]:
    """Строка PaddleOCR → слова; рамка слова — доля ширины строки по позиции символов."""
    x0, y0, x1, y1 = box
    n = len(text)
    if n == 0:
        return []
    width = x1 - x0
    words: list[OcrWordResult] = []
    pos = 0
    for token in text.split(" "):
        if token:
            start = text.index(token, pos)
            end = start + len(token)
            pos = end
            wx0 = x0 + int(width * start / n)
            wx1 = x0 + int(math.ceil(width * end / n))
            words.append(
                OcrWordResult(
                    text=token,
                    confidence=round(float(score), 4),
                    bbox=(wx0, y0, max(wx1, wx0 + 1), y1),
                    model=info.name,
                    version=info.version,
                )
            )
        else:
            pos += 1
    return words


def _poly_to_box(poly: Any) -> tuple[int, int, int, int]:
    arr = np.asarray(poly, dtype=np.float32).reshape(-1)
    if arr.size == 4:  # уже (x0, y0, x1, y1)
        return int(arr[0]), int(arr[1]), int(math.ceil(arr[2])), int(math.ceil(arr[3]))
    pts = arr.reshape(-1, 2)
    return (
        int(pts[:, 0].min()),
        int(pts[:, 1].min()),
        int(math.ceil(pts[:, 0].max())),
        int(math.ceil(pts[:, 1].max())),
    )


#: Язык PaddleOCR по умолчанию: ``ru`` есть и в 2.x (модель cyrillic), и в 3.x (PP-OCRv5 «eslav»: кириллица +
#: латиница). Код ``cyrillic`` в 3.x не существует — для совместимости со старыми настройками он переводится в ``ru``.
DEFAULT_PADDLE_LANG = "ru"
_PADDLE_LANG_ALIASES: dict[str, str] = {"cyrillic": "ru"}
#: Потолок потоков CPU: PaddleOCR 3.x по умолчанию берёт 10 потоков и в контейнере с меньшим числом ядер
#: (Docker Desktop, linux/arm64, 8 ядер) падает в ``predict()`` с SIGSEGV.
MAX_OCR_THREADS = 8


def _env_int(name: str) -> int | None:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        log.warning("%s=%r — не целое число, значение игнорируется", name, raw)
        return None


def paddle_cpu_threads() -> int:
    """Число потоков CPU для PaddleOCR (``cpu_threads``), не меньше 1.

    По умолчанию ``min(ядер, 8)``; env ``KUZATUV_OCR_THREADS`` переопределяет (но не больше числа ядер).
    Если задан ``OMP_NUM_THREADS``, потоков не больше него: при ``cpu_threads > OMP_NUM_THREADS`` paddle тоже
    падает с SIGSEGV. Это важно для дочерних процессов: ``import paddle`` выставляет родителю
    ``OMP_NUM_THREADS=1`` (если переменная не задана), и дочерний процесс её наследует.
    """
    cores = max(1, os.cpu_count() or 1)
    threads = min(cores, MAX_OCR_THREADS)
    explicit = _env_int("KUZATUV_OCR_THREADS")
    if explicit is not None:
        threads = max(1, explicit)
        if threads > cores:
            log.warning("KUZATUV_OCR_THREADS=%d больше числа ядер (%d) — беру %d", threads, cores, cores)
            threads = cores
    omp = _env_int("OMP_NUM_THREADS")
    if omp is not None and omp >= 1 and threads > omp:
        log.info("PaddleOCR: cpu_threads=%d ограничен OMP_NUM_THREADS=%d", threads, omp)
        threads = omp
    return threads


def _paddle_attempts(lang: str, threads: int) -> list[dict[str, Any]]:
    """Наборы параметров ``PaddleOCR(...)`` для разных версий пакета (пробуются по порядку)."""
    return [
        # 2.x: неизвестные 3.x параметры там не проверяются, поэтому 2.x — первым; в 3.x падает на show_log
        {"lang": lang, "use_angle_cls": False, "show_log": False, "use_gpu": False, "cpu_threads": threads},
        # 3.x: без UVDoc и классификатора ориентации документа — иначе рамки слов приходят в координатах
        # «выпрямленной» картинки, а не исходной (M9: рамка слова на баннере)
        {
            "lang": lang,
            "use_doc_orientation_classify": False,
            "use_doc_unwarping": False,
            "use_textline_orientation": False,
            "device": "cpu",
            "cpu_threads": threads,
        },
        {"lang": lang, "cpu_threads": threads},
    ]


class PaddleOCRBackend:
    """Запасной OCR на PaddleOCR (CPU)."""

    name = "paddleocr"

    def __init__(self, lang: str | None = None, cpu_threads: int | None = None) -> None:
        # paddlex при импорте проверяет доступность хостингов моделей по сети; рантайм работает без сети
        # (модели скачаны при сборке), поэтому проверку выключаем, если её не настроили явно
        os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")
        from paddleocr import PaddleOCR

        requested = (lang or os.environ.get("KUZATUV_PADDLE_LANG") or DEFAULT_PADDLE_LANG).strip()
        self.cpu_threads = max(1, cpu_threads) if cpu_threads else paddle_cpu_threads()
        langs = [requested]
        alias = _PADDLE_LANG_ALIASES.get(requested.lower())
        if alias and alias != requested:
            langs.append(alias)  # cyrillic (2.x) → ru (3.x)
        errors: list[str] = []
        for candidate in langs:
            for kwargs in _paddle_attempts(candidate, self.cpu_threads):
                try:
                    with warnings.catch_warnings():  # 3.x ругается на параметры 2.x перед отказом
                        warnings.simplefilter("ignore", DeprecationWarning)
                        self._engine = PaddleOCR(**kwargs)
                except (TypeError, ValueError) as exc:  # другой набор параметров / язык у другой версии
                    errors.append(f"{type(exc).__name__}: {exc}")
                    continue
                self.lang = candidate
                self.init_kwargs = dict(kwargs)
                if candidate != requested:
                    log.info("PaddleOCR: язык %r недоступен в этой версии, использую %r", requested, candidate)
                self._lock = threading.Lock()
                return
        raise RuntimeError(f"PaddleOCR не инициализирован (lang={requested!r}): {errors[-1] if errors else '?'}")

    def model_info(self) -> ModelInfo:
        return ModelInfo(
            name="paddleocr",
            version=package_version("paddleocr"),
            extra={"lang": self.lang, "cpu_threads": self.cpu_threads},
        )

    def _lines(self, arr: np.ndarray) -> list[tuple[str, float, tuple[int, int, int, int]]]:
        lines: list[tuple[str, float, tuple[int, int, int, int]]] = []
        if hasattr(self._engine, "predict"):  # PaddleOCR 3.x
            for res in self._engine.predict(arr) or []:
                data = res.json.get("res", res.json) if hasattr(res, "json") else res
                texts = data.get("rec_texts") or []
                scores = data.get("rec_scores") or []
                boxes = data.get("rec_boxes")
                if boxes is None or len(boxes) == 0:
                    boxes = data.get("rec_polys") or data.get("dt_polys") or []
                for text, score, box in zip(texts, scores, boxes, strict=False):
                    lines.append((str(text), float(score), _poly_to_box(box)))
            return lines
        result = self._engine.ocr(arr, cls=False)  # PaddleOCR 2.x: [[ [poly, (text, score)], ... ]]
        for page in result or []:
            for item in page or []:
                poly, (text, score) = item[0], item[1]
                lines.append((str(text), float(score), _poly_to_box(poly)))
        return lines

    def read(self, image: bytes | Image.Image) -> list[OcrWordResult]:
        img = load_image(image)
        arr = np.asarray(img, dtype=np.uint8)[:, :, ::-1].copy()  # PaddleOCR ждёт BGR, как cv2
        info = self.model_info()
        with self._lock:
            lines = self._lines(arr)
        words: list[OcrWordResult] = []
        for text, score, box in lines:
            words.extend(_split_line(text.strip(), score, box, info))
        return words


# ================================================================ нет движка


class NullOCR:
    """Ни Xattot, ни PaddleOCR не установлены: пустой список и предупреждение в лог (один раз)."""

    name = "none"

    def __init__(self, reason: str = "") -> None:
        self.reason = reason
        self._warned = False

    def model_info(self) -> ModelInfo:
        return ModelInfo(name="none", version="0", extra={"reason": self.reason} if self.reason else {})

    def read(self, image: bytes | Image.Image) -> list[OcrWordResult]:
        if not self._warned:
            self._warned = True
            log.warning(
                "OCR недоступен: нет ни Xattot (ONNX в %s), ни PaddleOCR — текст на картинках не распознаётся%s",
                xattot_model_dir(),
                f" ({self.reason})" if self.reason else "",
            )
        else:
            log.debug("OCR недоступен — пустой список")
        return []


# ================================================================ выбор движка


def _paddle_installed() -> bool:
    import importlib.util

    return importlib.util.find_spec("paddleocr") is not None


def _onnxruntime_installed() -> bool:
    import importlib.util

    return importlib.util.find_spec("onnxruntime") is not None


def select_ocr_backend(preference: str | None = None) -> OcrBackend:
    """Выбрать движок OCR: Xattot (если есть onnxruntime и модели) → PaddleOCR → ``NullOCR``."""
    pref = (preference or os.environ.get("KUZATUV_OCR_BACKEND") or "auto").strip().lower()
    if pref == "none":
        return NullOCR("KUZATUV_OCR_BACKEND=none")
    order = ["xattot", "paddle"] if pref == "auto" else [pref]
    reasons: list[str] = []
    for name in order:
        try:
            if name == "xattot":
                model_dir = xattot_model_dir()
                if not _onnxruntime_installed():
                    reasons.append("xattot: не установлен onnxruntime")
                    continue
                if not xattot_files_present(model_dir):
                    reasons.append(f"xattot: нет моделей в {model_dir}")
                    continue
                backend: OcrBackend = XattotOnnxOCR(model_dir)
            elif name in ("paddle", "paddleocr"):
                if not _paddle_installed():
                    reasons.append("paddleocr: не установлен")
                    continue
                backend = PaddleOCRBackend()
            else:
                reasons.append(f"неизвестный движок {name!r}")
                continue
        except Exception as exc:  # битые модели/пакет — пробуем следующий движок
            log.warning("OCR-движок %s не загрузился: %s", name, exc)
            reasons.append(f"{name}: ошибка загрузки: {type(exc).__name__}: {exc}")
            continue
        log.info("OCR: выбран движок %s (%s)", backend.name, backend.model_info().version)
        return backend
    return NullOCR("; ".join(reasons))


_OCR: OcrBackend | None = None
_OCR_LOCK = threading.Lock()


def get_ocr() -> OcrBackend:
    """Движок OCR процесса (выбирается и загружается один раз)."""
    global _OCR
    if _OCR is None:
        with _OCR_LOCK:
            if _OCR is None:
                _OCR = select_ocr_backend()
    return _OCR


def reset_ocr() -> None:
    """Сбросить выбранный движок (для тестов и после смены env)."""
    global _OCR
    with _OCR_LOCK:
        _OCR = None


def ocr_model_info() -> ModelInfo:
    return get_ocr().model_info()
