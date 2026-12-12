"""Проверка сложной отложенной выборки: python -m evaluation.validate_hard"""

import argparse
import hashlib
import json
import sys
from pathlib import Path

from .common import TYPES, read_records, validate_spans, write_json

GENRES = {"letter", "document", "interview", "chat"}


def validate_hard(root):
    root = Path(root).resolve()
    manifest = json.loads((root / "data/hard/manifest.json").read_text(encoding="utf-8"))
    seen_ids, seen_texts, stats = set(), set(), {}
    for split in ("dev", "test"):
        path = root / f"data/hard/hard_{split}.jsonl"
        rows = read_records(path)
        for row in rows:
            sid = row["id"]
            validate_spans(row["text"], row["entities"], sid, gold=True)
            if row["split"] != split or row.get("genre") not in GENRES or row.get("source") != "synthetic":
                raise ValueError(f"{sid}: неверные split, genre или source")
            if sid in seen_ids or row["text"] in seen_texts:
                raise ValueError(f"{sid}: повтор идентификатора или текста между частями")
            seen_ids.add(sid)
            seen_texts.add(row["text"])
            for item in row["preserve"]:
                if row["text"][item["start"]:item["end"]] != item["text"]:
                    raise ValueError(f"{sid}: неверный полезный фрагмент")
                if any(item["start"] < e["end"] and e["start"] < item["end"] for e in row["entities"]):
                    raise ValueError(f"{sid}: полезный фрагмент пересекает персональные данные")
            if not row["entities"] and "no_pii" not in row["tags"]:
                raise ValueError(f"{sid}: нет метки no_pii")
        distinct = {t: sum(len({e["entity_id"] for e in r["entities"] if e["label"] == t}) for r in rows) for t in TYPES}
        if split == "test" and min(distinct.values()) < 50:
            raise ValueError("В контрольной части меньше 50 сущностей одного из типов")
        if manifest["splits"][split]["distinct_entities"] != distinct or manifest["splits"][split]["examples"] != len(rows):
            raise ValueError(f"manifest не совпадает с hard_{split}")
        relative = f"data/hard/hard_{split}.jsonl"
        if hashlib.sha256(path.read_bytes()).hexdigest() != manifest["sha256"][relative]:
            raise ValueError(f"Контрольная сумма не совпадает: {relative}")
        stats[split] = {"examples": len(rows), "negative_examples": sum(not r["entities"] for r in rows),
                        "distinct_entities": distinct}
    return {"status": "valid", "version": manifest["version"], "stats": stats}


def main():
    parser = argparse.ArgumentParser(description="Проверка сложной отложенной выборки")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        report = validate_hard(args.root)
        if args.output:
            write_json(args.output, report)
        print(json.dumps(report, ensure_ascii=False, indent=2))
    except (ValueError, KeyError, OSError, TypeError) as exc:
        print(f"Ошибка проверки: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
