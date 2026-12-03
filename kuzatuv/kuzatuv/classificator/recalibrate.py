"""Пересчёт весов признаков по разметке инспекторов (этап M12, раздел 7.4 п. 3 ТЗ).

    python -m kuzatuv.classificator.recalibrate [--dry-run] [--min-labels 10] [--report отчёт.json]

1. Обучающая выборка: последняя метка каждого поста (``classificator.labels``: ``violation`` = 1, ``ok`` = 0) и
   его последний сигнал; признаки — **бинарные коды** сработавших признаков (по признакам активного набора).
2. Логистическая регрессия (scikit-learn), коэффициенты приводятся к шкале 0–40:
   ``w = round(40 × max(coef, 0) / max(coef⁺))``; отрицательный коэффициент → 0.
3. Результат — **черновики правил** (``status='draft'``) через ``knowledge.service.create_draft_rule`` для
   утверждения администратором; действующие правила не меняются. Признаки без данных в разметке не трогаются.
4. Отчёт печатается (и сохраняется в JSON при ``--report``).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from . import service
from .schemas import RecalibratedWeight, RecalibrationReport
from .scoring import FEATURES

#: верх шкалы весов-черновиков (7.4: «приведённые к шкале 0–40»)
WEIGHT_SCALE_MAX = 40
DEFAULT_MIN_LABELS = 10
CREATED_BY = "recalibrate"


def scale_coefficients(coefs: dict[str, float], scale_max: int = WEIGHT_SCALE_MAX) -> dict[str, int]:
    """Коэффициенты → целые веса 0..scale_max (максимальный положительный коэффициент = scale_max)."""
    top = max((c for c in coefs.values() if c > 0), default=0.0)
    if top <= 0:
        return {k: 0 for k in coefs}
    return {k: int(round(scale_max * max(c, 0.0) / top)) for k, c in coefs.items()}


def fit_logistic(rows: list[list[int]], y: list[int]) -> tuple[list[float], float, float]:
    """Логистическая регрессия на бинарных признаках: (коэффициенты, свободный член, точность на обучении)."""
    import numpy as np
    from sklearn.linear_model import LogisticRegression

    x = np.asarray(rows, dtype=float)
    target = np.asarray(y, dtype=int)
    model = LogisticRegression(C=1.0, solver="lbfgs", max_iter=1000, class_weight="balanced")
    model.fit(x, target)
    accuracy = float(model.score(x, target))
    return [float(c) for c in model.coef_[0]], float(model.intercept_[0]), accuracy


async def recalibrate(
    session: AsyncSession,
    *,
    dry_run: bool = False,
    min_labels: int = DEFAULT_MIN_LABELS,
    created_by: str = CREATED_BY,
) -> RecalibrationReport:
    rs = await service.load_rule_set(session)
    if rs is None:
        return RecalibrationReport(ok=False, message="Нет опубликованного набора правил", dry_run=dry_run)

    rule_by_feature: dict[str, Any] = {}
    for rule in rs.rules:
        cur = rule_by_feature.get(rule.feature)
        if cur is None or rule.weight > cur.weight:
            rule_by_feature[rule.feature] = rule
    features = [f for f in FEATURES if f in rule_by_feature]

    labels = await service.latest_labels(session)
    signals = await service.get_latest_signals(session, labels.keys())
    rows: list[list[int]] = []
    y: list[int] = []
    for post_id, label in sorted(labels.items()):
        sig = signals.get(post_id)
        if sig is None:
            continue
        codes = set(sig.feature_codes)
        rows.append([1 if f in codes else 0 for f in features])
        y.append(1 if label.label == "violation" else 0)

    report = RecalibrationReport(
        ok=False,
        message="",
        rule_set_version=rs.version,
        samples=len(rows),
        violations=sum(y),
        oks=len(y) - sum(y),
        dry_run=dry_run,
    )
    if len(rows) < min_labels:
        report.message = f"Недостаточно размеченных постов с сигналом: {len(rows)} (нужно не меньше {min_labels})"
        return report
    if report.violations == 0 or report.oks == 0:
        report.message = "Нужны метки обоих классов: violation и ok"
        return report

    support = [sum(r[i] for r in rows) for i in range(len(features))]
    used = [i for i, s in enumerate(support) if 0 < s]
    if not used:
        report.message = "Ни один признак не встречается в размеченных постах"
        return report
    coefs_used, intercept, accuracy = fit_logistic([[r[i] for i in used] for r in rows], y)
    coefs = {features[i]: c for i, c in zip(used, coefs_used, strict=True)}
    weights = scale_coefficients(coefs)
    report.train_accuracy = round(accuracy, 4)
    report.intercept = round(intercept, 4)

    create_draft = service.neighbor("knowledge", "create_draft_rule")
    list_rules = service.neighbor("knowledge", "list_rules")
    for i, feature in enumerate(features):
        rule = rule_by_feature[feature]
        item = RecalibratedWeight(
            feature=feature,
            rule_id=rule.id,
            rule_code=rule.code,
            current_weight=rule.weight,
            support=support[i],
            support_violation=sum(r[i] for r, t in zip(rows, y, strict=True) if t == 1),
        )
        if feature not in coefs:
            item.note = "нет данных в разметке — вес не меняется"
            report.weights.append(item)
            continue
        item.coefficient = round(coefs[feature], 4)
        item.new_weight = weights[feature]
        if item.new_weight == rule.weight:
            item.note = "вес не изменился"
        elif dry_run:
            item.note = "черновик не создан (--dry-run)"
        elif create_draft is None:
            item.note = "knowledge.service.create_draft_rule недоступен"
        else:
            existing = None
            if list_rules is not None:
                drafts = await service._call(list_rules, session, status="draft", code=rule.code)
                existing = next((d for d in drafts if d.weight == item.new_weight and d.created_by == created_by), None)
            if existing is not None:
                item.draft_rule_id = existing.id
                item.note = "такой черновик уже есть"
            else:
                draft = await service._call(
                    create_draft, session, code=rule.code, weight=item.new_weight, created_by=created_by
                )
                item.draft_rule_id = draft.id
                item.note = "создан черновик правила — нужно утверждение администратором"
                report.drafts_created += 1
        report.weights.append(item)

    report.ok = True
    report.message = (
        f"Обучено на {report.samples} постах (violation: {report.violations}, ok: {report.oks}); "
        f"черновиков создано: {report.drafts_created}. Действующие правила не изменены."
    )
    return report


def format_report(report: RecalibrationReport) -> str:
    lines = [
        "Пересчёт весов признаков (логистическая регрессия по меткам инспекторов)",
        f"Набор правил: v{report.rule_set_version}" if report.rule_set_version else "Набор правил: —",
        f"Размеченных постов: {report.samples} (violation: {report.violations}, ok: {report.oks})",
    ]
    if report.train_accuracy is not None:
        lines.append(f"Точность на обучающей выборке: {report.train_accuracy:.2%}")
    if report.weights:
        lines.append("")
        lines.append(f"{'Признак':<22}{'Текущий':>8}{'Коэфф.':>9}{'Новый':>7}{'Постов':>8}  Примечание")
        for w in report.weights:
            coef = f"{w.coefficient:.3f}" if w.coefficient is not None else "—"
            new = str(w.new_weight) if w.new_weight is not None else "—"
            cur = str(w.current_weight) if w.current_weight is not None else "—"
            draft = f" (черновик #{w.draft_rule_id})" if w.draft_rule_id else ""
            lines.append(f"{w.feature:<22}{cur:>8}{coef:>9}{new:>7}{w.support:>8}  {w.note or ''}{draft}")
    lines.append("")
    lines.append(report.message)
    return "\n".join(lines)


async def _run(args: argparse.Namespace) -> RecalibrationReport:
    from kuzatuv.core.db import dispose_engine, session_scope
    from kuzatuv.core.logging import setup_logging

    setup_logging()
    try:
        async with session_scope() as session:
            return await recalibrate(session, dry_run=args.dry_run, min_labels=args.min_labels)
    finally:
        await dispose_engine()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m kuzatuv.classificator.recalibrate",
        description="Новые веса признаков по меткам инспекторов → черновики правил в knowledge (не автозамена).",
    )
    parser.add_argument("--dry-run", action="store_true", help="только отчёт, без черновиков правил")
    parser.add_argument("--min-labels", type=int, default=DEFAULT_MIN_LABELS, help="минимум размеченных постов")
    parser.add_argument("--report", help="сохранить отчёт в JSON-файл")
    args = parser.parse_args(argv)
    report = asyncio.run(_run(args))
    print(format_report(report))
    if args.report:
        Path(args.report).write_text(
            json.dumps(report.model_dump(mode="json"), ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"Отчёт сохранён: {args.report}")
    return 0 if report.ok else 1


if __name__ == "__main__":
    sys.exit(main())
