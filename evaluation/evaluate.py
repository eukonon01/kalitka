"""Строгая оценка границ и типов сущностей; без вызовов внешних моделей."""

import argparse
import csv
import json
import sys
from itertools import combinations
from pathlib import Path

from .common import TYPES, read_records, validate_spans, write_json


def metrics(tp, fp, fn):
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {"tp": tp, "fp": fp, "fn": fn, "support": tp + fn,
            "precision": precision, "recall": recall, "f1": f1}


def evaluate(gold_rows, prediction_rows, split="test"):
    if split not in {"dev", "test", "all"}:
        raise ValueError("split должен быть dev, test или all")
    gold, pred = {}, {}
    for row in gold_rows:
        if row["id"] in gold:
            raise ValueError(f"Дублирующийся id эталона: {row['id']}")
        validate_spans(row["text"], row["entities"], row["id"], gold=True)
        gold[row["id"]] = row
    selected = {sid: row for sid, row in gold.items() if split == "all" or row.get("split") == split}
    if not selected:
        raise ValueError("Выбранная выборка пуста")
    for row in prediction_rows:
        sid = row.get("id")
        if sid not in gold or sid in pred:
            raise ValueError(f"Неизвестный или повторный id предсказания: {sid}")
        validate_spans(gold[sid]["text"], row.get("entities"), sid)
        if "text" in row and row["text"] != gold[sid]["text"]:
            raise ValueError(f"{sid}: текст предсказания отличается от исходного")
        pred[sid] = row
    missing = set(selected) - set(pred)
    if missing:
        raise ValueError(f"Нет результатов для {len(missing)} примеров. Даже пустой ответ требует entities: []. Первый: {sorted(missing)[0]}")
    totals = {label: [0, 0, 0] for label in TYPES}
    errors = []
    protected_total = protected_intersected = 0
    link_tp = link_fp = link_fn = matched_mentions = gold_mentions = 0
    ids_available = True
    negative_samples = negative_samples_with_fp = 0
    for sid, row in selected.items():
        ge = {(e["label"], e["start"], e["end"]): e for e in row["entities"]}
        pe = {(e["label"], e["start"], e["end"]): e for e in pred[sid]["entities"]}
        matched = ge.keys() & pe.keys()
        for label in TYPES:
            totals[label][0] += sum(k[0] == label for k in matched)
            totals[label][1] += sum(k[0] == label for k in pe.keys() - ge.keys())
            totals[label][2] += sum(k[0] == label for k in ge.keys() - pe.keys())
        for kind, keys in [("false_negative", ge.keys() - pe.keys()), ("false_positive", pe.keys() - ge.keys())]:
            for label, start, end in sorted(keys, key=lambda k: (k[1], k[2], k[0])):
                errors.append({"id": sid, "error": kind, "label": label, "start": start, "end": end, "text": row["text"][start:end]})
        if not ge:
            negative_samples += 1
            negative_samples_with_fp += bool(pe)
        for item in row.get("preserve", []):
            protected_total += 1
            protected_intersected += any(item["start"] < e["end"] and e["start"] < item["end"] for e in pe.values())
        matched_mentions += len(matched)
        gold_mentions += len(ge)
        ids_available = ids_available and all("entity_id" in e for e in pe.values())
        for left, right in combinations(sorted(matched), 2):
            if "entity_id" not in pe[left] or "entity_id" not in pe[right]:
                continue
            same_gold = ge[left]["entity_id"] == ge[right]["entity_id"]
            same_pred = pe[left]["entity_id"] == pe[right]["entity_id"]
            link_tp += same_gold and same_pred
            link_fp += not same_gold and same_pred
            link_fn += same_gold and not same_pred
    by_type = {label: metrics(*totals[label]) for label in TYPES}
    overall = metrics(*(sum(v[i] for v in totals.values()) for i in range(3)))
    thresholds = {
        "overall_recall": {"minimum": 0.95, "actual": overall["recall"], "passed": overall["recall"] >= 0.95},
        "overall_precision": {"minimum": 0.90, "actual": overall["precision"], "passed": overall["precision"] >= 0.90},
        "recall_by_type": {t: {"minimum": 0.90, "actual": v["recall"], "passed": v["recall"] >= 0.90} for t, v in by_type.items()},
    }
    return {
        "status": "evaluated", "split": split, "examples": len(selected), "matching": "exact_label_start_end",
        "overall": overall, "by_type": by_type,
        "macro": {m: sum(v[m] for v in by_type.values()) / len(TYPES) for m in ["precision", "recall", "f1"]},
        "thresholds": thresholds,
        "thresholds_passed": thresholds["overall_recall"]["passed"] and thresholds["overall_precision"]["passed"] and all(v["passed"] for v in thresholds["recall_by_type"].values()),
        "negative_examples": {"total": negative_samples, "with_false_positives": negative_samples_with_fp},
        "protected_fragments": {"total": protected_total, "intersected_by_predictions": protected_intersected,
                                "uncovered_rate": (protected_total - protected_intersected) / protected_total if protected_total else None,
                                "scope": "span intersections only; not a check of the final anonymized text"},
        "linking": {"available": ids_available and matched_mentions > 0, "scope": "pairs within exactly matched mentions of each example",
                    "matched_mentions": matched_mentions, "gold_mentions": gold_mentions,
                    "coverage": matched_mentions / gold_mentions if gold_mentions else None,
                    "pair_metrics": metrics(link_tp, link_fp, link_fn) if ids_available and matched_mentions > 0 else None},
        "errors": errors,
    }


def save_report(report, output):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    write_json(output / "metrics.json", {k: v for k, v in report.items() if k != "errors"})
    columns = ["label", "tp", "fp", "fn", "support", "precision", "recall", "f1"]
    with (output / "metrics.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        for label, row in [("OVERALL", report["overall"]), *report["by_type"].items()]:
            writer.writerow({"label": label, **row})
    with (output / "errors.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["id", "error", "label", "start", "end", "text"])
        writer.writeheader()
        writer.writerows(report["errors"])


def main():
    parser = argparse.ArgumentParser(description="Оценка готовых предсказаний распознавания")
    parser.add_argument("--gold", type=Path, default=Path("data/dataset.jsonl"))
    parser.add_argument("--predictions", type=Path, required=True)
    parser.add_argument("--split", choices=["dev", "test", "all"], default="test")
    parser.add_argument("--output", type=Path, default=Path("reports/evaluation"))
    parser.add_argument("--require-thresholds", action="store_true")
    args = parser.parse_args()
    try:
        report = evaluate(read_records(args.gold), read_records(args.predictions), args.split)
        save_report(report, args.output)
        print(json.dumps({"split": report["split"], "examples": report["examples"], "overall": report["overall"], "thresholds_passed": report["thresholds_passed"]}, ensure_ascii=False, indent=2))
        return 2 if args.require_thresholds and not report["thresholds_passed"] else 0
    except (ValueError, KeyError, OSError, TypeError) as exc:
        print(f"Ошибка оценки: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
