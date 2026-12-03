"""Проверка инференса в собранном образе (7.8).

``python scripts/check_inference.py [--require-ocr] [--drop-broken-ocr]``

* PDQ, CLIP, MinHash считаются на пробной картинке в этом процессе (CLIP — из кэша, без сети при
  ``HF_HUB_OFFLINE=1``): вектор 512, норма 1; PDQ — 256 бит.
* OCR проверяется **реальным распознаванием** в отдельном процессе: движок может не просто отсутствовать, а падать
  нативно (segfault) — такой процесс не должен ронять проверку. Пробная картинка — синтетический баннер
  ``data/synthetic/out/images/banner_ocr_kazino.jpg`` (если есть) или надпись KAZINO BONUS, нарисованная Pillow;
  ожидается слово ``kazino`` с уверенностью и рамкой.
* OCR не работает: ``--require-ocr`` → код 1; ``--drop-broken-ocr`` → пакет ``paddleocr`` удаляется из окружения,
  чтобы inference штатно деградировал (раздел 7.8: «нет обоих — пустой список и предупреждение в лог»), а не ронял
  ``worker-pipeline`` на первой картинке; затем проверяется, что ``available()["ocr"]`` ложно.

Код возврата: 0 — PDQ/CLIP/MinHash работают и OCR работает (или не требуется); 1 — иначе.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BANNER = ROOT / "data" / "synthetic" / "out" / "images" / "banner_ocr_kazino.jpg"
EXPECTED_WORD = "kazino"
PROBE_TIMEOUT = 600


def probe_image() -> bytes:
    if BANNER.is_file():
        return BANNER.read_bytes()
    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("RGB", (640, 160), (255, 255, 255))
    ImageDraw.Draw(img).text((20, 40), "KAZINO BONUS", fill=(0, 0, 0), font=ImageFont.load_default(size=64))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def check_core_models() -> dict[str, str]:
    """PDQ, CLIP и MinHash в этом процессе; исключение — модель недоступна."""
    from kuzatuv.inference import service

    data = probe_image()
    avail = service.available()
    missing = [name for name in ("pdq", "clip", "minhash") if not avail.get(name)]
    if missing:
        raise RuntimeError(f"недоступны: {', '.join(missing)}")
    bits, _quality = service.pdq(data)
    if len(bits) != 256 or set(bits) - {"0", "1"}:
        raise RuntimeError(f"PDQ вернул {len(bits)} символов вместо 256 бит")
    vec = service.clip(data)
    norm = sum(v * v for v in vec) ** 0.5
    if len(vec) != 512 or abs(norm - 1.0) > 1e-3:
        raise RuntimeError(f"CLIP вернул вектор длины {len(vec)} с нормой {norm:.4f}")
    service.minhash("kazino bonus 200 foiz")
    info = service.model_info()
    return {name: f"{info[name].name} {info[name].version}" for name in ("pdq", "clip", "minhash")}


def ocr_probe_main() -> int:
    """Тело дочернего процесса: распознать пробную картинку и вывести JSON."""
    from kuzatuv.inference import service

    if not service.available()["ocr"]:
        print(json.dumps({"ok": False, "reason": service.model_info()["ocr"].extra.get("reason", "нет движка")}))
        return 0
    words = service.ocr(probe_image())
    texts = [w.text for w in words]
    good = [
        w
        for w in words
        if w.text.lower() == EXPECTED_WORD and 0.0 <= w.confidence <= 1.0 and len(w.bbox) == 4 and w.model and w.version
    ]
    info = service.model_info()["ocr"]
    print(json.dumps({"ok": bool(good), "engine": f"{info.name} {info.version}", "words": texts}, ensure_ascii=False))
    return 0


def probe_ocr(cmd: list[str] | None = None, timeout: float = PROBE_TIMEOUT) -> tuple[bool, str]:
    """Реальный OCR в дочернем процессе. ``(работает, пояснение)``; segfault/таймаут — ``False``."""
    cmd = cmd or [sys.executable, str(Path(__file__).resolve()), "--ocr-probe"]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=ROOT, check=False)
    except subprocess.TimeoutExpired:
        return False, f"OCR не ответил за {timeout:.0f} с"
    if proc.returncode != 0:
        tail = " ".join((proc.stderr or "").strip().splitlines()[-3:])
        return False, f"процесс OCR завершился с кодом {proc.returncode}: {tail}"
    lines = [ln for ln in (proc.stdout or "").splitlines() if ln.startswith("{")]
    if not lines:
        return False, "процесс OCR ничего не вернул"
    result = json.loads(lines[-1])
    if result.get("ok"):
        return True, f"{result['engine']}: {' '.join(result['words'])}"
    if "reason" in result:
        return False, f"движок OCR недоступен: {result['reason']}"
    return False, f"{result.get('engine')}: слово {EXPECTED_WORD!r} не найдено, распознано {result.get('words')}"


def drop_paddleocr(python: str = sys.executable) -> None:
    """Удалить paddleocr (сломанный движок) — inference выберет NullOCR."""
    uv = shutil.which("uv")
    if uv:
        cmd = [uv, "pip", "uninstall", "--python", python, "paddleocr"]
    else:
        cmd = [python, "-m", "pip", "uninstall", "-y", "paddleocr"]
    subprocess.run(cmd, check=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Проверка инференса в образе (7.8)")
    parser.add_argument("--require-ocr", action="store_true", help="код 1, если OCR не работает")
    parser.add_argument("--drop-broken-ocr", action="store_true", help="удалить paddleocr, если OCR падает")
    parser.add_argument("--ocr-probe", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.ocr_probe:
        return ocr_probe_main()

    try:
        core = check_core_models()
    except Exception as exc:
        print(f"ОШИБКА: PDQ/CLIP/MinHash не работают: {exc}", file=sys.stderr)
        return 1
    print(f"PDQ/CLIP/MinHash работают: {core}")

    ok, detail = probe_ocr()
    if ok:
        print(f"OCR работает: {detail}")
        return 0
    print(f"ВНИМАНИЕ: OCR не работает — {detail}", file=sys.stderr)
    if args.require_ocr:
        return 1
    if args.drop_broken_ocr and "движок OCR недоступен" not in detail:
        drop_paddleocr()
        env = dict(os.environ)
        check = subprocess.run(
            [sys.executable, "-c", "from kuzatuv.inference import service as s; print(s.available()['ocr'])"],
            capture_output=True,
            text=True,
            env=env,
            cwd=ROOT,
            check=False,
        )
        if check.stdout.strip().splitlines()[-1:] != ["False"]:
            print("ОШИБКА: после удаления paddleocr OCR всё ещё выбран", file=sys.stderr)
            return 1
        print("paddleocr удалён: inference деградирует штатно (ocr() → [] с предупреждением в лог)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
