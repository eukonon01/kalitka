"""Передаёт детектору только text, без эталонных сущностей и метаданных."""

import argparse
import importlib
import json
import sys
from pathlib import Path

from .common import read_records, validate_spans


def main():
    parser = argparse.ArgumentParser(description="Вызов функции детектора в формате module:function")
    parser.add_argument("--data", type=Path, default=Path("data/dataset.jsonl"))
    parser.add_argument("--detector", required=True)
    parser.add_argument("--split", choices=["dev", "test"], default="dev")
    parser.add_argument("--output", type=Path, default=Path("predictions.jsonl"))
    args = parser.parse_args()
    try:
        module_name, function_name = args.detector.split(":", 1)
        detector = getattr(importlib.import_module(module_name), function_name)
        predictions = []
        for row in read_records(args.data):
            if row["split"] == args.split:
                entities = detector(row["text"])
                validate_spans(row["text"], entities, row["id"])
                predictions.append({"id": row["id"], "entities": entities})
        if not predictions:
            raise ValueError("Выбранная выборка пуста")
        # Результат записывается лишь после успешной обработки всей выборки.
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in predictions), encoding="utf-8")
        print(f"Сохранено {len(predictions)} результатов: {args.output}")
    except (ValueError, KeyError, OSError, TypeError, ImportError, AttributeError) as exc:
        print(f"Ошибка детектора: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
