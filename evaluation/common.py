import json
from pathlib import Path

TYPES = ("PERSON", "PHONE", "EMAIL", "ADDRESS", "DOCUMENT")


def read_records(path):
    path = Path(path)
    with path.open(encoding="utf-8-sig") as f:
        if path.suffix.lower() == ".json":
            rows = json.load(f)
            if not isinstance(rows, list):
                raise ValueError("JSON должен содержать массив записей")
        else:
            rows = []
            for line_number, line in enumerate(f, 1):
                if line.strip():
                    try:
                        rows.append(json.loads(line))
                    except json.JSONDecodeError as exc:
                        raise ValueError(f"{path.name}, строка {line_number}: некорректный JSON") from exc
    if not rows:
        raise ValueError("Файл записей пуст")
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str) or not row["id"]:
            raise ValueError("У каждой записи должен быть непустой строковый id")
        if row["id"] in seen:
            raise ValueError(f"Повторный id: {row['id']}")
        seen.add(row["id"])
    return rows


def validate_spans(text, entities, sample_id, gold=False):
    if not isinstance(text, str) or not isinstance(entities, list):
        raise ValueError(f"{sample_id}: нужны строка text и массив entities")
    intervals, keys, object_types = [], set(), {}
    for entity in entities:
        if not isinstance(entity, dict):
            raise ValueError(f"{sample_id}: сущность должна быть объектом")
        start, end = entity.get("start"), entity.get("end")
        label = entity.get("label")
        if type(start) is not int or type(end) is not int or not 0 <= start < end <= len(text):
            raise ValueError(f"{sample_id}: неверные границы {start}:{end}")
        if label not in TYPES:
            raise ValueError(f"{sample_id}: неизвестный тип {label!r}")
        if "text" in entity and entity["text"] != text[start:end]:
            raise ValueError(f"{sample_id}: text сущности не соответствует границам")
        if gold and ("text" not in entity or "entity_id" not in entity):
            raise ValueError(f"{sample_id}: в эталоне нужны text и entity_id")
        if "entity_id" in entity:
            object_id = entity["entity_id"]
            if not isinstance(object_id, str) or not object_id:
                raise ValueError(f"{sample_id}: entity_id должен быть непустой строкой")
            if object_id in object_types and object_types[object_id] != label:
                raise ValueError(f"{sample_id}: один entity_id использован для разных типов")
            object_types[object_id] = label
        key = (label, start, end)
        if key in keys:
            raise ValueError(f"{sample_id}: дублирующаяся сущность {key}")
        keys.add(key)
        intervals.append((start, end))
    intervals.sort()
    if any(right[0] < left[1] for left, right in zip(intervals, intervals[1:])):
        raise ValueError(f"{sample_id}: пересекающиеся сущности не поддерживаются контрактом")


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
