"""Сборка сложной отложенной выборки из текстов с разметкой. Python 3.10+.

    python scripts/build_hard_set.py

Читает scripts/hard_texts_dev.py и scripts/hard_texts_test.py, пишет
data/hard/hard_dev.jsonl, data/hard/hard_test.jsonl и data/hard/manifest.json.
"""

import hashlib
import importlib.util
import json
import re
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LABELS = {"P": "PERSON", "T": "PHONE", "E": "EMAIL", "A": "ADDRESS", "D": "DOCUMENT"}
TYPES = ("PERSON", "PHONE", "EMAIL", "ADDRESS", "DOCUMENT")
MARK = re.compile(r"⟦([PTEAD#]) ([^|⟧]+)\|([^⟧]+)⟧")


def parse(markup, sample_id):
    text, entities, preserve, last = [], [], [], 0
    length = 0
    for match in MARK.finditer(markup):
        literal = markup[last:match.start()]
        text.append(literal)
        length += len(literal)
        code, key, value = match.groups()
        start, end = length, length + len(value)
        if code == "#":
            preserve.append({"start": start, "end": end, "text": value, "kind": key})
        else:
            owner = re.match(r"[a-z]*\d+", key)
            if not owner:
                raise ValueError(f"{sample_id}: неверный идентификатор {key!r}")
            entities.append({"start": start, "end": end, "text": value, "label": LABELS[code],
                             "entity_id": key, "person_id": owner.group()})
        text.append(value)
        length = end
        last = match.end()
    text.append(markup[last:])
    result = "".join(text)
    if "⟦" in result or "⟧" in result:
        raise ValueError(f"{sample_id}: незакрытая разметка")
    return result, entities, preserve


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def build(items, split):
    records = []
    for i, (genre, tags, markup) in enumerate(items, 1):
        sample_id = f"hard_{split}_{i:03d}"
        text, entities, preserve = parse(markup, sample_id)
        tags = list(tags)
        if not entities:
            tags.append("no_pii")
        if preserve:
            tags.append("useful_values")
        if len(entities) > len({e["entity_id"] for e in entities}):
            tags.append("repeated_entity")
        records.append({"id": sample_id, "text": text, "entities": entities, "preserve": preserve, "split": split,
                        "genre": genre, "template_id": sample_id, "tags": tags, "source": "synthetic",
                        "file_path": None})
    return records


def stats(records):
    return {
        "examples": len(records),
        "negative_examples": sum(not r["entities"] for r in records),
        "entity_mentions": {t: sum(e["label"] == t for r in records for e in r["entities"]) for t in TYPES},
        "distinct_entities": {t: sum(len({e["entity_id"] for e in r["entities"] if e["label"] == t}) for r in records) for t in TYPES},
        "tags": dict(sorted(Counter(tag for r in records for tag in r["tags"]).items())),
    }


def main():
    out = ROOT / "data" / "hard"
    out.mkdir(parents=True, exist_ok=True)
    manifest = {"version": "1.0", "created_on": "2026-11-02", "builder": "scripts/build_hard_set.py",
                "annotation_guide": "ANNOTATION_GUIDE.md, раздел «Сложная выборка»", "splits": {}, "sha256": {}}
    for split, module in [("dev", "hard_texts_dev"), ("test", "hard_texts_test")]:
        if not (ROOT / "scripts" / f"{module}.py").exists():
            continue
        records = build(getattr(load(module), split.upper()), split)
        path = out / f"hard_{split}.jsonl"
        path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records), encoding="utf-8")
        manifest["splits"][split] = stats(records)
        manifest["sha256"][f"data/hard/hard_{split}.jsonl"] = hashlib.sha256(path.read_bytes()).hexdigest()
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest["splits"], ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
