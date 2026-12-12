"""Падеж имени при обратной подстановке маски PERSON_n.

Модель пишет «письмо для PERSON_1». Если вернуть исходную форму «Анна Петрова»,
получится «письмо для Анна Петрова». Здесь по предлогу перед маской определяется
падеж, и имя склоняется морфологическим словарём pymorphy (идёт вместе с Natasha).

Склоняем только при однозначном предлоге и только когда у имени есть слово, по
которому понятен род. В остальных случаях возвращается исходная форма: лучше
не склонить, чем склонить неправильно. Без pymorphy подстановка работает как раньше.
"""

import re
from functools import lru_cache

PREPOSITION_CASE = {
    "для": "gent", "у": "gent", "от": "gent", "до": "gent", "без": "gent", "из": "gent", "около": "gent",
    "возле": "gent", "после": "gent", "кроме": "gent", "вместо": "gent", "ради": "gent", "среди": "gent",
    "против": "gent", "напротив": "gent", "мимо": "gent",
    "к": "datv", "ко": "datv", "благодаря": "datv", "согласно": "datv",
    "о": "loct", "об": "loct", "обо": "loct", "при": "loct",
    "с": "ablt", "со": "ablt", "между": "ablt", "над": "ablt", "перед": "ablt",
    "про": "accs", "через": "accs",
}
NAME_TAGS = ("Name", "Surn", "Patr")


# Natasha оборачивает pymorphy2 и принимает падежи в обозначениях Universal Dependencies.
# Сам pymorphy2 0.9 на Python 3.11+ без заплатки не запускается, а обёртка Natasha работает.
UD_CASE = {"nomn": "Nom", "gent": "Gen", "datv": "Dat", "accs": "Acc", "ablt": "Ins", "loct": "Loc"}


@lru_cache(maxsize=1)
def _morph():
    try:
        from natasha import MorphVocab
        return MorphVocab()
    except Exception:  # noqa: BLE001 - без словаря просто не склоняем
        return None


def target_case(prefix):
    """Падеж по последнему слову перед маской, если это однозначный предлог."""
    match = re.search(r"(?:^|[^\w])([А-Яа-яЁё]+)\s+$", prefix)
    return PREPOSITION_CASE.get(match.group(1).lower()) if match else None


def _same_shape(source, word):
    if source.isupper():
        return word.upper()
    return "-".join(part[:1].upper() + part[1:] if src[:1].isupper() else part
                    for src, part in zip(source.split("-"), word.split("-")))


@lru_cache(maxsize=4096)
def inflect_name(value, case):
    morph = _morph()
    if morph is None:
        return value
    words = list(re.finditer(r"[А-ЯЁа-яё]{2,}(?:-[А-ЯЁа-яё]+)*", value))
    options = []
    for match in words:
        parses = [p for p in morph.parse(match.group()) if any(t in p.tag for t in NAME_TAGS)]
        options.append(parses)
    # Без имени или отчества род по одной фамилии не определить: «Петрова» бывает и
    # женской фамилией, и мужской в родительном падеже.
    if not any(any(("Name" in p.tag or "Patr" in p.tag) for p in parses) for parses in options):
        return value
    anchor = next(parses for parses in options if any(("Name" in p.tag or "Patr" in p.tag) for p in parses))
    # Ищем разбор, при котором все слова имени стоят в одном падеже и одного рода.
    # Несклоняемые варианты («Анне» как отдельное имя) проверяем последними.
    for base in sorted(anchor, key=lambda p: ("Fixd" in p.tag, -p.score)):
        if "Surn" in base.tag:
            continue
        gender, current = base.tag.gender, base.tag.case
        chosen = []
        for parses in options:
            fit = sorted((p for p in parses if p.tag.case == current and (p.tag.gender in (gender, None) or "Fixd" in p.tag)),
                         key=lambda p: ("Fixd" in p.tag, -p.score))
            chosen.append(fit[0] if fit else None)
        if all(c is not None or not parses for c, parses in zip(chosen, options)):
            if current == case:
                return value
            result, last = [], 0
            for match, parse in zip(words, chosen):
                result.append(value[last:match.start()])
                inflected = parse.inflect({UD_CASE[case]}) if parse is not None else None
                result.append(_same_shape(match.group(), inflected.word) if inflected else match.group())
                last = match.end()
            result.append(value[last:])
            return "".join(result)
    return value
