"""Замена найденных ПД масками вида PERSON_1 и обратная подстановка."""

import importlib
import re

from .inflect import inflect_name, target_case

LABELS = ("PERSON", "PHONE", "EMAIL", "ADDRESS", "DOCUMENT")
MARKER_RE = re.compile(r"\b(?:" + "|".join(LABELS) + r")_\d+\b")


def load_detector(spec):
    module_name, function_name = spec.split(":", 1)
    try:
        module = importlib.import_module(module_name)
    except ImportError as exc:
        raise RuntimeError(f"Детектор {spec} не загружается ({exc}). Для гибридного нужен пакет natasha; "
                           "без него задайте KALITKA_DETECTOR=baseline.regex_detector:detect") from exc
    return getattr(module, function_name)


def normalized(label, value):
    """Нормализация для совпадения одного значения в разных полях запроса."""
    if label == "PHONE":
        digits = re.sub(r"\D", "", value)
        return "7" + digits[1:] if len(digits) == 11 and digits.startswith("8") else digits
    if label in ("DOCUMENT", "EMAIL"):
        return re.sub(r"[\s-]", "", value).lower()
    return re.sub(r"\s+", " ", value).strip().lower()


FIELD_SEPARATOR = "\n\n"


class Masker:
    def __init__(self, detect):
        self.detect = detect

    def mask(self, text, table):
        masked, counts = self.mask_many([text], table)
        return masked[0], counts

    def mask_many(self, texts, table):
        """Маскирует все текстовые поля запроса одним проходом детектора.

        Поля склеиваются через пустую строку, поэтому связи детектора (entity_id)
        действуют между полями: «Анна Петрова» в инструкции и «Анны Петровой»
        в истории получают одну маску. Совпадающие значения в разных запросах
        одной сессии находятся по нормализованному значению из таблицы.
        Возвращает список текстов с масками и число замен по типам.
        """
        joined = FIELD_SEPARATOR.join(texts)
        table.surfaces.clear()
        bounds, position = [], 0
        for text in texts:
            bounds.append((position, position + len(text)))
            position += len(text) + len(FIELD_SEPARATOR)
        entities = []
        for e in self.detect(joined):
            # Фрагмент через границу двух полей отбрасывается как ошибка склейки.
            if e["label"] in LABELS and any(s <= e["start"] and e["end"] <= t for s, t in bounds):
                entities.append(e)
        groups = {}
        for e in entities:
            groups.setdefault((e["label"], e.get("entity_id") or id(e)), []).append(e)
        markers = {}
        for (label, _), items in groups.items():
            keys = [normalized(label, joined[e["start"]:e["end"]]) for e in items]
            marker = table.marker_for(label, keys, joined[items[0]["start"]:items[0]["end"]])
            for e in items:
                markers[(e["start"], e["end"])] = marker
        for e in sorted(entities, key=lambda e: e["start"]):
            table.surfaces.setdefault(markers[(e["start"], e["end"])], []).append(joined[e["start"]:e["end"]])
        result, counts = [], {}
        for start, end in bounds:
            text = joined[start:end]
            for e in sorted((e for e in entities if start <= e["start"] and e["end"] <= end), key=lambda e: e["start"], reverse=True):
                text = text[:e["start"] - start] + markers[(e["start"], e["end"])] + text[e["end"] - start:]
                counts[e["label"]] = counts.get(e["label"], 0) + 1
            result.append(text)
        return result, counts

    @staticmethod
    def unmask(text, table, inflect=True):
        """Подставляет исходные значения вместо масок.

        Неизвестные маски остаются как есть: подставлять наугад нельзя. Имя после
        однозначного предлога ставится в нужный падеж («для PERSON_1» -> «для Анны Петровой»).
        """
        seen = {}

        def restore(match):
            # k-е упоминание маски получает k-ю форму из запроса: «Роман Белов», затем «Р. С. Белов».
            occurrence = seen.get(match.group(), 0)
            seen[match.group()] = occurrence + 1
            value = table.original(match.group(), occurrence)
            if value is None:
                return match.group()
            if inflect and match.group().startswith("PERSON_"):
                case = target_case(text[max(0, match.start() - 20):match.start()])
                if case:
                    return inflect_name(value, case)
            return value
        return MARKER_RE.sub(restore, text)
