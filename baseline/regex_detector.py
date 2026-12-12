"""Базовый детектор персональных данных на правилах (регулярные выражения и словарь имён).

Контракт тот же, что ждёт evaluation.predict и сервис:
    detect(text) -> [{"label", "start", "end", "text", "entity_id"}, ...]
Границы в символах Python, конец не включается. Пересечений в ответе нет.

Детектор нужен как точка отсчёта для гибридного варианта с NER-моделью.
Правила подбирались только на выборке dev. Только стандартная библиотека.
"""

import re

__version__ = "regex-baseline-1.0"

TYPES = ("PERSON", "PHONE", "EMAIL", "ADDRESS", "DOCUMENT")

# ---------------------------------------------------------------- имена

MALE_NAMES = """Александр Алексей Анатолий Андрей Антон Аркадий Арсений Артём Артем Артур Богдан Борис
Вадим Валентин Валерий Василий Виктор Виталий Владимир Владислав Всеволод Вячеслав Геннадий Георгий
Герман Глеб Григорий Давид Даниил Денис Дмитрий Евгений Егор Ефим Захар Иван Игорь Илья Кирилл
Константин Лев Леонид Лука Макар Максим Марк Матвей Мирон Михаил Никита Николай Олег Павел Пётр Петр
Платон Ростислав Роман Руслан Савелий Семён Семен Сергей Станислав Степан Тимофей Тимур Фёдор Федор
Филипп Эдуард Эмиль Эрик Юрий Яков Ярослав Айдар Ильдар Ильнур Марат Рамиль Ринат Рустам Тагир""".split()

FEMALE_NAMES = """Александра Алёна Алена Алина Алиса Анастасия Ангелина Анна Антонина Арина Валентина Валерия
Варвара Василиса Вера Вероника Виктория Галина Дарья Диана Ева Евгения Екатерина Елена Елизавета Есения
Жанна Злата Зинаида Зоя Инна Ирина Камила Кира Кристина Ксения Лариса Лейла Лидия Людмила Майя
Маргарита Марина Мария Милана Надежда Наталья Наталия Ника Нина Оксана Олеся Ольга Полина Раиса Регина
Римма Светлана София Софья Таисия Тамара Татьяна Ульяна Эвелина Эльвира Юлия Яна Гульнара Любовь""".split()

IRREGULAR = {
    "Павел": {"Павла", "Павлу", "Павлом", "Павле"},
    "Лев": {"Льва", "Льву", "Львом", "Льве"},
    "Пётр": {"Петра", "Петру", "Петром", "Петре"},
    "Петр": {"Петра", "Петру", "Петром", "Петре"},
    "Любовь": {"Любови", "Любовью"},
}


def name_forms(name):
    """Падежные формы имени по обычным правилам склонения."""
    forms = {name}
    if name in IRREGULAR:
        return forms | IRREGULAR[name]
    stem = name[:-1]
    if name.endswith("ия"):
        forms |= {stem + "и", stem + "ю", stem + "ей"}
    elif name.endswith("я"):
        forms |= {stem + "и", stem + "е", stem + "ю", stem + "ей", stem + "ёй"}
    elif name.endswith("а"):
        forms |= {stem + ("и" if stem[-1] in "гкхжшчщ" else "ы"), stem + "е", stem + "у",
                  stem + ("ей" if stem[-1] in "жшчщц" else "ой")}
    elif name.endswith("ий"):
        forms |= {stem + "я", stem + "ю", stem + "ем", stem + "и"}
    elif name.endswith(("й", "ь")):
        forms |= {stem + "я", stem + "ю", stem + "ем", stem + "е"}
    else:
        forms |= {name + "а", name + "у", name + "ом", name + "е"}
    return forms


FIRST_FORMS = sorted({f for n in MALE_NAMES + FEMALE_NAMES for f in name_forms(n)}, key=len, reverse=True)
FIRST = r"(?:" + "|".join(FIRST_FORMS) + r")\b"
PATRONYMIC = r"[А-ЯЁ][а-яё]*(?:(?:ович|евич|ич)(?:а|у|ем|е)?|(?:овн|евн|ичн)(?:а|ы|е|у|ой))\b"
# Слова с заглавной буквы, которые часто стоят после имени, но фамилией не являются.
NOT_SURNAME = r"(?!(?:Телефон|Почта|Адрес|Паспорт|Документ|Email|Связь|Контакт|Контакты|Спасибо|Да|Нет)\b)"
SURNAME = NOT_SURNAME + r"[А-ЯЁ][а-яё]+(?:-[А-ЯЁ][а-яё]+)?\b"
# Когда фамилия стоит первой, требуем типичное окончание, иначе «Заявитель Анна Сергеевна» станет именем.
SURNAME_LIKE = (r"[А-ЯЁ][а-яё]*(?:ов|ев|ёв|ин|ын|ий|ой|ый|ых|их|ко|ук|юк|ян|дзе|швили|ман|берг|штейн)"
                r"(?:а|у|ым|ом|е|ой|ы|ого|ому|им|ую|ая)?\b")
INITIAL = r"[А-ЯЁ]\.[^\S\n]?"
SEP = r"[^\S\n]+"  # пробелы без перевода строки: имя не переносится на другую строку

PERSON_PATTERNS = [
    # Имя Отчество Фамилия, в любом падеже
    re.compile(rf"\b{FIRST}{SEP}{PATRONYMIC}{SEP}{SURNAME}"),
    # Фамилия Имя Отчество
    re.compile(rf"\b{SURNAME_LIKE}{SEP}{FIRST}{SEP}{PATRONYMIC}"),
    # Имя Фамилия (второе слово не отчество)
    re.compile(rf"\b{FIRST}{SEP}(?!{PATRONYMIC}){SURNAME}"),
    # И. О. Фамилия, И.О. Фамилия, И. Фамилия
    re.compile(rf"(?<![\w.])(?:{INITIAL}){{1,2}}{SURNAME}"),
    # Фамилия И. О.
    re.compile(rf"\b{SURNAME_LIKE}{SEP}[А-ЯЁ]\.(?:[^\S\n]?[А-ЯЁ]\.)?"),
]

# ---------------------------------------------------------------- контакты

EMAIL_RE = re.compile(
    r"(?<![\w.+-])[A-Za-z0-9](?:[A-Za-z0-9._%+-]*[A-Za-z0-9_+-])?"
    r"@(?:[A-Za-zА-Яа-яЁё0-9](?:[A-Za-zА-Яа-яЁё0-9-]*[A-Za-zА-Яа-яЁё0-9])?\.)+[A-Za-zА-Яа-яЁё]{2,}(?![\w-])"
)

PHONE_RE = re.compile(
    r"(?<![\w+])(?:\+7|8)[\s-]?(?:\(\d{3}\)|\d{3})[\s-]?\d{3}[\s-]?\d{2}[\s-]?\d{2}(?![\w])"
)

# ---------------------------------------------------------------- документы

PASSPORT_RE = re.compile(r"(?<![\w-])\d{2}\s?\d{2}\s\d{6}(?![\w-])")
PASSPORT_SOLID_RE = re.compile(r"(?<![\w-])\d{10}(?![\w-])")
LICENSE_RE = re.compile(r"(?<![\w-])\d{2}\s?[АВЕКМНОРСТУХ]{2}\s?\d{6}(?![\w-])")
SNILS_RE = re.compile(r"(?<![\w-])\d{3}-\d{3}-\d{3}[\s-]\d{2}(?![\w-])")
SNILS_SOLID_RE = re.compile(r"(?<![\w-])\d{11}(?![\w-])")

DOC_WORDS = re.compile(r"паспорт|документ|удостоверени|снилс|страхов|в/у|ву\b", re.I)
# Подписи, после которых похожее на документ число обычно является кодом.
CODE_WORDS = re.compile(r"артикул|код|накладн|парти|поставщик|стенд|заказ|товар|модел", re.I)


def label_window(text, start, size=40):
    """Подпись слева от значения: текст до ближайшей границы фразы."""
    left = text[max(0, start - size):start]
    cut = max(left.rfind(ch) for ch in ".;,\n")
    return left[cut + 1:] if cut >= 0 else left


def snils_valid(value):
    digits = re.sub(r"\D", "", value)
    if len(digits) != 11:
        return False
    number, check = digits[:9], int(digits[9:])
    if int(number) <= 1001998:
        return True  # для самых ранних номеров контрольная сумма не определена
    total = sum(int(d) * (9 - i) for i, d in enumerate(number))
    expected = total if total < 100 else 0 if total in (100, 101) else total % 101
    return (0 if expected == 100 else expected) == check


def document_candidates(text):
    for match in SNILS_RE.finditer(text):
        window = label_window(text, match.start())
        if snils_valid(match.group()) or re.search(r"снилс|страхов", window, re.I):
            yield match.start(), match.end()
    for match in SNILS_SOLID_RE.finditer(text):
        if re.search(r"снилс|страхов", label_window(text, match.start()), re.I) and snils_valid(match.group()):
            yield match.start(), match.end()
    for regex in (PASSPORT_RE, LICENSE_RE):
        for match in regex.finditer(text):
            window = label_window(text, match.start())
            if DOC_WORDS.search(window) or not CODE_WORDS.search(window):
                yield match.start(), match.end()
    for match in PASSPORT_SOLID_RE.finditer(text):
        if re.search(r"паспорт", label_window(text, match.start()), re.I):
            yield match.start(), match.end()

# ---------------------------------------------------------------- адреса

CITY = r"(?:г\.\s?|город\s|пос\.\s?|посёлок\s|поселок\s|пгт\.?\s|с\.\s|село\s|дер\.\s|деревня\s)[А-ЯЁ][а-яё]+(?:[\s-][А-ЯЁ][а-яё]+)?"
REGION = r"(?:[А-ЯЁ][а-яё]+(?:ая|ий)\s(?:обл\.|область|край)|(?:Республика|респ\.)\s[А-ЯЁ][а-яё]+)"
STREET_TYPE = (r"(?:ул\.|улица|пр-т|просп\.|проспект|пер\.|переулок|б-р|бульвар|ш\.|шоссе|наб\.|набережная"
               r"|пл\.|площадь|мкр\.|микрорайон|проезд|тупик|аллея)")
STREET_NAME = r"(?:\d{1,2}-?(?:я|й|го)?\s)?[А-ЯЁ][а-яё]+(?:[\s-][А-ЯЁ][а-яё]+)?"
STREET = rf"(?:{STREET_TYPE}\s?{STREET_NAME}|{STREET_NAME}\s{STREET_TYPE})"
HOUSE = r"(?:(?:д\.|дом)\s?)?\d+[а-яА-Я]?(?:/\d+)?(?:,?\s(?:корп\.|корпус|к\.|стр\.|строение)\s?\d+[а-я]?)?"
FLAT = r"(?:,\s(?:кв\.|квартира|оф\.|офис|пом\.|помещение)\s?\d+)?"
ADDRESS_TAIL = rf"(?:{REGION},\s)?(?:{CITY},\s)?{STREET},\s{HOUSE}{FLAT}(?![\w])"
# Два варианта: с почтовым индексом и без него. Иначе хвост номера документа
# перед адресом («99 00 001777, г. ...») принимается за индекс и адрес теряется.
ADDRESS_RES = [re.compile(rf"(?<![\w])\d{{6}},\s{ADDRESS_TAIL}"), re.compile(rf"(?<![\w]){ADDRESS_TAIL}")]

# ---------------------------------------------------------------- сборка ответа

PRIORITY = {"EMAIL": 5, "PHONE": 4, "DOCUMENT": 4, "ADDRESS": 3, "PERSON": 2}
ENDINGS = ("ого", "ому", "ыми", "ими", "ой", "ую", "ая", "ий", "ый", "ым", "им", "ом", "а", "у", "е", "ы")


def candidates(text):
    for match in EMAIL_RE.finditer(text):
        yield "EMAIL", match.start(), match.end()
    for match in PHONE_RE.finditer(text):
        yield "PHONE", match.start(), match.end()
    for start, end in document_candidates(text):
        yield "DOCUMENT", start, end
    for regex in ADDRESS_RES:
        for match in regex.finditer(text):
            yield "ADDRESS", match.start(), match.end()
    for regex in PERSON_PATTERNS:
        for match in regex.finditer(text):
            yield "PERSON", match.start(), match.end()


def surname_stem(word):
    for ending in ENDINGS:
        if word.endswith(ending) and len(word) - len(ending) >= 3:
            return word[: -len(ending)]
    return word


def object_key(label, value):
    """Ключ для связывания повторных упоминаний одного объекта внутри текста."""
    if label == "PHONE":
        digits = re.sub(r"\D", "", value)
        return "7" + digits[1:] if digits.startswith("8") else digits
    if label == "DOCUMENT":
        return re.sub(r"[\s-]", "", value).upper()
    if label == "EMAIL":
        return value.lower()
    if label == "ADDRESS":
        return re.sub(r"\W+", " ", value.lower()).strip()
    words = re.findall(r"[А-ЯЁ][а-яё]+(?:-[А-ЯЁ][а-яё]+)?|[А-ЯЁ]\.", value)
    if not words:
        return value
    if words[0].endswith("."):  # И. О. Фамилия
        initial, surname = words[0][0], words[-1]
    elif words[-1].endswith("."):  # Фамилия И. О.
        initial, surname = words[1][0], words[0]
    elif re.fullmatch(PATRONYMIC, words[-1]) and len(words) == 3:  # Фамилия Имя Отчество
        initial, surname = words[1][0], words[0]
    else:  # Имя [Отчество] Фамилия
        initial, surname = words[0][0], words[-1]
    return initial + "|" + surname_stem(surname)


def detect(text):
    found = set(candidates(text))
    # Сначала более надёжные типы, затем более длинные фрагменты.
    ordered = sorted(found, key=lambda c: (-PRIORITY[c[0]], -(c[2] - c[1]), c[1]))
    chosen = []
    for label, start, end in ordered:
        if all(end <= s or e <= start for _, s, e in chosen):
            chosen.append((label, start, end))
    chosen.sort(key=lambda c: c[1])
    ids, counters, result = {}, {}, []
    for label, start, end in chosen:
        value = text[start:end]
        key = (label, object_key(label, value))
        if key not in ids:
            counters[label] = counters.get(label, 0) + 1
            ids[key] = f"{label.lower()}_{counters[label]}"
        result.append({"label": label, "start": start, "end": end, "text": value, "entity_id": ids[key]})
    return result
