"""python -m evaluation.validate --root . --output reports/dataset_validation.json"""

import argparse
import csv
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

from .common import TYPES, read_records, validate_spans, write_json
from .docx_text import docx_text

FILE_FORMATS = {".txt": "txt", ".docx": "docx"}


def validate_dataset(root):
    root = Path(root).resolve()
    rows = read_records(root / "data/dataset.jsonl")
    if len(rows) != 300:
        raise ValueError("Ожидаются ровно 300 примеров")
    if json.loads((root / "data/dataset.json").read_text(encoding="utf-8")) != rows:
        raise ValueError("JSON и JSONL содержат разные данные")
    with (root / "data/registry.csv").open(encoding="utf-8-sig", newline="") as source:
        registry = list(csv.DictReader(source))
    if len(registry) != len(rows) or len({r['id'] for r in registry}) != len(rows):
        raise ValueError("CSV-реестр неполон или содержит дубли")
    registered = {r["id"]: r for r in registry}
    hashes, files, stats = set(), set(), {}
    templates = {s: set() for s in ["dev", "test"]}
    for row in rows:
        sid = row["id"]
        validate_spans(row.get("text"), row.get("entities"), sid, gold=True)
        split = row.get("split")
        if split not in templates or row.get("source") != "synthetic":
            raise ValueError(f"{sid}: неверные split/source")
        if row.get("genre") not in {"letter", "document", "interview"}:
            raise ValueError(f"{sid}: неизвестный жанр")
        templates[split].add(row["template_id"])
        for field in ["split", "source", "genre", "template_id"]:
            if registered.get(sid, {}).get(field) != str(row[field]):
                raise ValueError(f"{sid}: поле {field} не совпадает с CSV")
        checksum = hashlib.sha256(row["text"].encode("utf-8")).hexdigest()
        if checksum in hashes:
            raise ValueError("В корпусе найдены одинаковые тексты")
        hashes.add(checksum)
        if registered[sid]["text_sha256"] != checksum or int(registered[sid]["entity_count"]) != len(row["entities"]):
            raise ValueError(f"{sid}: неверный хеш или число сущностей в реестре")
        for span in row.get("preserve", []):
            start, end = span["start"], span["end"]
            if type(start) is not int or type(end) is not int or not 0 <= start < end <= len(row["text"]):
                raise ValueError(f"{sid}: неверные границы полезного фрагмента")
            if span["text"] != row["text"][start:end]:
                raise ValueError(f"{sid}: неверный полезный фрагмент")
            if any(start < e["end"] and e["start"] < end for e in row["entities"]):
                raise ValueError(f"{sid}: полезный фрагмент пересекает персональные данные")
        path = row.get("file_path")
        if registered[sid]["file_path"] != (path or ""):
            raise ValueError(f"{sid}: несовпадение пути в реестре")
        suffix = Path(path).suffix if path else ""
        if registered[sid]["format"] != FILE_FORMATS.get(suffix, "record" if not path else "?"):
            raise ValueError(f"{sid}: несовпадение формата")
        if path:
            local = (root / path).resolve()
            if not local.is_relative_to(root) or local.suffix not in FILE_FORMATS or local in files:
                raise ValueError(f"{sid}: неверный или повторный путь файла")
            content = docx_text(local) if local.suffix == ".docx" else local.read_bytes().decode("utf-8")
            if content != row["text"]:
                raise ValueError(f"{sid}: текст файла {local.suffix} отличается от записи")
            files.add(local)
        elif not row["entities"] and "no_pii" not in row["tags"]:
            raise ValueError(f"{sid}: отсутствует метка no_pii")
    if templates["dev"] & templates["test"]:
        raise ValueError("Шаблонные семейства пересекаются между выборками")
    on_disk = {p.resolve() for p in (root / "data/files").iterdir() if p.is_file()}
    if len(files) != 30 or files != on_disk:
        raise ValueError("Ожидаются ровно 30 учтённых файлов без лишних")
    file_formats = Counter(p.suffix for p in files)
    if file_formats[".txt"] != 15 or file_formats[".docx"] != 15:
        raise ValueError("Ожидаются 15 файлов TXT и 15 файлов DOCX")
    # В отличие от template_id, этот отпечаток проверяет и фактический каркас текста.
    fingerprints = {s: set() for s in templates}
    for row in rows:
        spans = [(e["start"], e["end"], e["label"]) for e in row["entities"]]
        spans += [(p["start"], p["end"], "KEEP:" + p["kind"]) for p in row["preserve"]]
        normalized = row["text"]
        for start, end, label in sorted(spans, reverse=True):
            normalized = normalized[:start] + "<" + label + ">" + normalized[end:]
        fingerprints[row["split"]].add(hashlib.sha256(normalized.encode()).hexdigest())
    if fingerprints["dev"] & fingerprints["test"]:
        raise ValueError("Одинаковый каркас текста попал в обе выборки")
    for split in ["dev", "test"]:
        subset = [r for r in rows if r["split"] == split]
        counts = Counter(e["label"] for r in subset for e in r["entities"])
        distinct = {label: sum(len({e["entity_id"] for e in r["entities"] if e["label"] == label}) for r in subset) for label in TYPES}
        if len(subset) != (200 if split == "dev" else 100):
            raise ValueError("Нарушено разделение 200/100")
        if split == "test" and any(distinct[label] < 50 for label in TYPES):
            raise ValueError("В контроле менее 50 отдельных сущностей одного из типов")
        if not any(not r["entities"] for r in subset):
            raise ValueError("Не хватает отрицательных примеров")
        tags = Counter(tag for r in subset for tag in r["tags"])
        for required in ["name_inflection", "repeated_entity", "multiple_people", "contact_like_product_code", "document_like_code"]:
            if not tags[required]:
                raise ValueError(f"{split}: отсутствует сложный случай {required}")
        stats[split] = {"examples": len(subset), "files": sum(bool(r["file_path"]) for r in subset),
                        "file_formats": dict(sorted(Counter(Path(r["file_path"]).suffix[1:] for r in subset if r["file_path"]).items())),
                        "negative_examples": sum(not r["entities"] for r in subset),
                        "templates": len(templates[split]), "entity_mentions": dict(counts),
                        "distinct_entities": distinct, "tags": dict(tags)}
    manifest = json.loads((root / "data/manifest.json").read_text(encoding="utf-8"))
    if manifest["stats"] != stats or manifest["examples"] != len(rows):
        raise ValueError("Статистика manifest не совпадает с корпусом")
    expected_paths = {"data/dataset.jsonl", "data/dataset.json", "data/registry.csv"} | {str(p.relative_to(root)) for p in files}
    if set(manifest["sha256"]) != expected_paths:
        raise ValueError("Неполный список контрольных сумм")
    for relative, checksum in manifest["sha256"].items():
        if hashlib.sha256((root / relative).read_bytes()).hexdigest() != checksum:
            raise ValueError(f"Контрольная сумма не совпадает: {relative}")
    return {"status": "valid", "dataset_version": manifest.get("dataset_version", "1.0"), "examples": len(rows),
            "files": len(files), "file_formats": dict(sorted((k[1:], v) for k, v in file_formats.items())), "stats": stats,
            "checks": {"offsets": True, "json_jsonl_equivalent": True, "registry_consistent": True,
                       "files_match": True, "no_duplicate_texts": True, "templates_disjoint": True,
                       "normalized_templates_disjoint": True, "minimum_test_entities_met": True,
                       "manifest_checksums": True}, "model_quality": "not_evaluated"}


def main():
    parser = argparse.ArgumentParser(description="Проверка целостности и требований к корпусу")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        report = validate_dataset(args.root)
        if args.output:
            write_json(args.output, report)
        print(json.dumps(report, ensure_ascii=False, indent=2))
    except (ValueError, KeyError, OSError, TypeError) as exc:
        print(f"Ошибка проверки: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
