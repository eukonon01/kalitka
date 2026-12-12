"""Гибридный детектор персональных данных.

Телефоны, почта и документы ищутся правилами: у них строгий формат, а контекст
нужен только чтобы отличить документ или телефон от похожего кода. Имена и адреса
ищутся вместе: модель Natasha (NER и морфология) плюс правила и словарь имён.
Повторные упоминания одного человека связываются в один entity_id.

Контракт тот же, что у базового детектора: detect(text) -> список сущностей
{"label", "start", "end", "text", "entity_id"} без пересечений.
Правила подбирались на dev и hard_dev.
"""

import re
from functools import lru_cache

from baseline import regex_detector as rx

from .names import COMMON_WORDS, LEXICON

__version__ = "hybrid-1.1"

TYPES = rx.TYPES
PRIORITY = {"EMAIL": 5, "PHONE": 4, "DOCUMENT": 4, "ADDRESS": 3, "PERSON": 2}

# ------------------------------------------------------------------ Natasha


@lru_cache(maxsize=1)
def _natasha():
    from natasha import Doc, NewsEmbedding, NewsMorphTagger, NewsNERTagger, Segmenter
    embedding = NewsEmbedding()
    return Doc, Segmenter(), NewsMorphTagger(embedding), NewsNERTagger(embedding)


def natasha_parse(text):
    """Спаны PER/LOC/ORG, а для каждого токена его часть речи и род по контексту."""
    Doc, segmenter, morph, ner = _natasha()
    doc = Doc(text)
    doc.segment(segmenter)
    doc.tag_morph(morph)
    doc.tag_ner(ner)
    tokens = {t.start: (t.stop, t.pos, (t.feats or {}).get("Gender")) for t in doc.tokens}
    return [(s.type, s.start, s.stop) for s in doc.spans], tokens


@lru_cache(maxsize=1)
def _morph():
    from natasha import MorphVocab
    return MorphVocab()


NOT_NAME_POS = {"VERB", "INFN", "GRND", "PRTF", "PRTS", "ADVB", "PREP", "CONJ", "PRCL", "INTJ", "NPRO", "PRED", "COMP", "NUMR", "NOUN"}


@lru_cache(maxsize=8192)
def not_name_word(word):
    """Известное словарю слово без разборов «имя», «фамилия», «отчество»: глагол или обычное
    существительное («Модератор», «Ответьте»). Прилагательные не отсекаются: бывают фамилии
    вроде Белый."""
    if word in LEXICON or re.fullmatch(PATR, word):
        return False
    if "-" in word:
        # В двойной фамилии обе части с заглавной (Римская-Корсакова), «Трек-номер» не имя.
        return any(part[:1].islower() or not_name_word(part) for part in word.split("-") if part)
    morph = _morph()
    if not morph.word_is_known(word):
        return False
    parses = morph.parse(word)
    if any(tag in parse.tag for parse in parses for tag in ("Name", "Surn", "Patr")):
        return False
    return parses[0].tag.POS in NOT_NAME_POS


def clean_ner_person(text, start, end, tokens):
    """Обрезает спан PER от Natasha: не через перевод строки, без служебных слов по краям.

    «Модератор», «Ответьте Юлии Романовой» и подобное модель иногда считает именем.
    """
    if "\n" in text[start:end]:
        end = start + text[start:end].index("\n")
    words = [(s, t[0], t[1]) for s, t in sorted(tokens.items()) if start <= s and t[0] <= end and re.match(r"\w", text[s])]

    def not_name(item):
        s, e, pos = item
        return pos == "VERB" or not_name_word(text[s:e])

    while words and not_name(words[0]):
        words.pop(0)
    while words and not_name(words[-1]):
        words.pop()
    return (words[0][0], words[-1][1]) if words else None


ABBREVIATIONS = {"СНИЛС", "ИНН", "ОГРН", "КПП", "ООО", "ОАО", "ЗАО", "ПАО", "АО", "ИП", "МФЦ", "ТЦ", "ВУ", "ФИО",
                 "РФ", "ТС", "НДС", "ОМС", "СНТ", "ЖК", "ТСЖ", "УК", "ГИБДД", "МВД", "ВК", "МН"}


def case_normalized(text):
    """Слова ЗАГЛАВНЫМИ буквами переводятся в обычный вид. Длина строки не меняется."""
    return re.sub(r"\b[А-ЯЁ]{2,}\b", lambda m: m.group() if m.group() in ABBREVIATIONS else m.group()[0] + m.group()[1:].lower(), text)

# ------------------------------------------------------------------ имена


def _alternation(words):
    return "(?:" + "|".join(sorted(set(words), key=len, reverse=True)) + ")"


FIRST = _alternation(LEXICON) + r"\b"
FIRST_LOW = _alternation(f.lower() for f in LEXICON) + r"\b"
FIRST_LOW_SAFE = _alternation(f.lower() for f, v in LEXICON.items() if v[2] not in COMMON_WORDS) + r"\b"
PATR = rx.PATRONYMIC
SEP = r"[^\S\n]+"
TITLE_WORDS = r"(?:Уважаем|уважаем|Дорог|дорог|Господин|господин|Госпож|госпож|Граждан|граждан|Товарищ|товарищ)[а-яё]*"
SURNAME = r"(?!(?:Телефон|Почта|Адрес|Паспорт|Документ|Связь|Контакт|Контакты|Спасибо|Да|Нет|Привет|Здравствуйте|Добрый)\b)[А-ЯЁ][а-яё]+(?:-[А-ЯЁ][а-яё]+)?\b"
SUFFIXES = r"(?:ов|ев|ёв|ин|ын|ий|ой|ый|ых|их|ко|ук|юк|ян|дзе|швили|ман|берг|штейн|ец|ак|як)"
ENDINGS = r"(?:а|у|ым|ом|е|ой|ы|ого|ому|им|ую|ая)?"
SURNAME_LIKE = rf"(?!{TITLE_WORDS}\b)[А-ЯЁ][а-яё]*{SUFFIXES}{ENDINGS}(?:-[А-ЯЁ][а-яё]+)?\b"
SURNAME_LOW = rf"[а-яё]+{SUFFIXES}{ENDINGS}\b"
SHORT_SURNAME = r"(?:Ли|Ко|Ким|Цой|Пак|О|Ан|Хан|Тен|Ни)\b"
INITIAL = r"[А-ЯЁ]\.[^\S\n]?"
TITLE = r"(?:г-н|г-жа|господин|госпожа|гражданин|гражданка|гр\.|тов\.|уважаем[а-яё]*|Г-н|Г-жа|Господин|Госпожа|Гражданин|Гражданка|Гр\.|Уважаем[а-яё]*)"

PERSON_PATTERNS = [
    re.compile(rf"\b{FIRST}{SEP}{PATR}{SEP}{SURNAME}"),                      # Имя Отчество Фамилия
    re.compile(rf"\b{SURNAME_LIKE}{SEP}{FIRST}(?:{SEP}{PATR})?"),            # Фамилия Имя [Отчество]
    re.compile(rf"\b{FIRST}{SEP}(?!{PATR}){SURNAME}"),                       # Имя Фамилия
    re.compile(rf"\b{FIRST}{SEP}{PATR}"),                                    # Имя Отчество
    re.compile(rf"(?<![\w.])(?:{INITIAL}){{1,2}}{SURNAME}"),                 # И. О. Фамилия
    re.compile(rf"\b(?:{SURNAME_LIKE}|{SHORT_SURNAME}){SEP}[А-ЯЁ]\.(?:[^\S\n]?[А-ЯЁ]\.)?"),  # Фамилия И. О.
]
PERSON_LOW_PATTERNS = [re.compile(rf"(?<![\w-]){FIRST_LOW}{SEP}{SURNAME_LOW}")]
TITLE_SURNAME = re.compile(rf"(?<![\w-]){TITLE}{SEP}({SURNAME})")
LONE_FIRST = re.compile(rf"(?<![\w-]){FIRST}")
LONE_FIRST_LOW = re.compile(rf"(?<![\w-]){FIRST_LOW_SAFE}")
# Конструкции, после которых имя обозначает памятник, музей, улицу и т. п., а не человека.
NAMED_AFTER = re.compile(r"(?:памятник|музе|(?<!от )имени|по местам|театр|премии|премия|библиотек)[а-яё]*\s+$", re.I)

# ------------------------------------------------------------------ адреса

CAP = r"[А-ЯЁ][а-яё]+"
CAPWORDS = rf"{CAP}(?:(?:-на-|-|\s){CAP}){{0,2}}"
CITY_MARK = r"(?i:г\.\s?|г\s|город\s|пос\.\s?|посёлок\s|поселок\s|пгт\.?\s|с\.\s|село\s|дер\.\s|деревня\s|станица\s|рп\.?\s)"
CITY = rf"{CITY_MARK}{CAPWORDS}"
REGION = rf"(?:{CAP}(?:ая|ий|ой)\s(?i:обл\.|область|край)|(?i:республика|респ\.)\s{CAP}(?:\s{CAP})?)"
ST_TYPE = (r"(?i:улица|ул\.|ул|проспект|просп\.|пр-т|пр\.|переулок|пер\.|бульвар|б-р|шоссе|ш\.|набережная|наб\."
           r"|площадь|пл\.|микрорайон|мкр\.|мкр|проезд|тупик|аллея|тракт|квартал|кв-л)")
STREET_NAME = rf"(?:\d{{1,2}}-?(?:я|й|го|ая|ий)?\s)?{CAP}(?:(?:-|\s){CAP}){{0,2}}"
STREET = rf"(?:{ST_TYPE}\s?{STREET_NAME}|{STREET_NAME}\s{ST_TYPE})"
HOUSE_NUM = r"\d{1,4}[а-яА-Я]?(?:/\d{1,3}[а-яА-Я]?)?(?:-\d{1,4})?(?![\w/])"
HOUSE = rf"(?:(?i:д\.|дом|д)\s?)?{HOUSE_NUM}"
BLOCK = r"(?:,?\s(?i:корп\.|корпус|к\.|стр\.|строение)\s?\d{1,3}[а-яА-Я]?)"
ENTRANCE = r"(?:,?\s(?i:подъезд|под\.)\s?\d{1,2})"
FLAT = r"(?:,?\s(?i:квартира|кв\.|кв|офис|оф\.|помещение|пом\.|комната|комн\.|участок|уч\.)\s?\d{1,5}[а-яА-Я]?)"
TAIL = rf"{BLOCK}?{ENTRANCE}?{FLAT}{{0,2}}"
ADDRESS_CORE = re.compile(rf"(?<![\w]){STREET}(?:,\s?|\s){HOUSE}{TAIL}")
ADDRESS_UNTYPED = re.compile(rf"(?<![\w])(?P<city>{CITY}|{CAPWORDS}),\s(?:{STREET_NAME})\s{HOUSE_NUM}{TAIL}")
ADDRESS_SNT = re.compile(rf"(?<![\w])(?:{REGION},\s)?СНТ\s«[^»\n]{{1,40}}»,\s(?:{STREET},\s)?(?i:участок|уч\.)\s?\d{{1,4}}")
LEFT_PARTS = [re.compile(rf"{CITY}(?:,\s?|\s)$"), re.compile(rf"(?P<bare>{CAPWORDS}),\s?$"),
              re.compile(rf"{REGION},?\s$"), re.compile(r"(?<![\w])(?<!\d )\d{6},?\s$")]
RIGHT_CITY = re.compile(rf"^(?:,\s?|\s){CITY}|^,\s?(?P<bare>{CAPWORDS})(?=[\s.,;!?)]|$)")
CITIES = set("""Москва Санкт-Петербург Новосибирск Екатеринбург Казань Нижний Новгород Челябинск Красноярск Самара Уфа
Ростов-на-Дону Омск Краснодар Воронеж Пермь Волгоград Саратов Тюмень Тольятти Ижевск Барнаул Ульяновск Иркутск
Хабаровск Ярославль Владивосток Махачкала Томск Оренбург Кемерово Новокузнецк Рязань Набережные Челны Астрахань
Пенза Киров Липецк Чебоксары Балашиха Калининград Тула Ставрополь Курск Улан-Удэ Сочи Тверь Магнитогорск Иваново
Брянск Белгород Сургут Владимир Архангельск Чита Калуга Смоленск Волжский Курган Череповец Орёл Владикавказ
Вологда Саранск Мурманск Якутск Тамбов Грозный Стерлитамак Кострома Петрозаводск Нижневартовск Новороссийск
Йошкар-Ола Химки Подольск Зеленодольск Альметьевск Нижнекамск Рыбинск Новомосковск Красногорск Пятигорск
Ереван Минск Алматы Астана Ташкент Бишкек""".replace("Нижний Новгород", "Нижний_Новгород").replace("Набережные Челны", "Набережные_Челны").replace("_", " ").split())
CITIES |= {"Нижний Новгород", "Набережные Челны"}

# ------------------------------------------------------------------ телефоны и документы

PHONE_PATTERNS = [
    rx.PHONE_RE,
    re.compile(r"(?<![\w+])(?:\+7|8)[\s-]?(?:\(\d{3}\)|\d{3})[\s-]?\d{3}[\s-]?\d{4}(?![\w])"),
    re.compile(r"(?<![\w+(])\(\d{3}\)[\s-]?\d{3}[\s-]?\d{2}[\s-]?\d{2}(?![\w])"),
]
LOCAL_PHONE = re.compile(r"(?<![\w-])\d{3}-\d{2}-\d{2}(?![\w-])")
PHONE_WORDS = re.compile(r"тел|номер|звон|моб|внутр|вотсап|whatsapp|связ", re.I)
CODE_WORDS = re.compile(r"артикул|код|накладн|парти|поставщик|стенд|заказ|товар|модел|поручени|счёт|счет|трек|"
                        r"отслежива|посылк|отправлени|серийн|номер|№|s/n|инн|огрн|кпп|бик", re.I)
DOC_WORDS = re.compile(r"паспорт|документ|удостоверени|снилс|страхов|в/у|\bву\b|права|загран|серия|серии", re.I)
PASSPORT_NO = re.compile(r"(?<![\w-])\d{2}\s?\d{2}\s?(?:№|N|номер)\s?\d{6}(?![\w-])")
PASSPORT_33 = re.compile(r"(?<![\w-])\d{2}\s?\d{2}\s\d{3}\s\d{3}(?![\w-])")
SNILS_SPACED = re.compile(r"(?<![\w-])\d{3}\s\d{3}\s\d{3}\s\d{2}(?![\w-])")
FOREIGN_PASSPORT = re.compile(r"(?<![\w-])\d{2}\s?\d{7}(?![\w-])")


def label(text, start, size=60):
    """Подпись слева до ближайшей границы: «Номер накладной», «паспорт серия» и т. п."""
    left = text[max(0, start - size):start]
    cut = max(left.rfind(ch) for ch in ".;\n,(")
    return left[cut + 1:] if cut >= 0 else left


def wide_left(text, start, size=100):
    return text[max(0, start - size):start]


def document_candidates(text, contacts):
    found = []
    for regex in (rx.SNILS_RE, SNILS_SPACED):
        for m in regex.finditer(text):
            if rx.snils_valid(m.group()) or re.search(r"снилс|страхов", label(text, m.start()), re.I):
                found.append((m.start(), m.end(), True))
    for m in rx.SNILS_SOLID_RE.finditer(text):
        if re.search(r"снилс|страхов", label(text, m.start()), re.I) and rx.snils_valid(m.group()):
            found.append((m.start(), m.end(), True))
    for m in FOREIGN_PASSPORT.finditer(text):
        if re.search(r"загран", label(text, m.start()), re.I):
            found.append((m.start(), m.end(), True))
    for regex in (rx.PASSPORT_RE, rx.LICENSE_RE, PASSPORT_NO, PASSPORT_33):
        for m in regex.finditer(text):
            found.append((m.start(), m.end(), False))
    for m in rx.PASSPORT_SOLID_RE.finditer(text):
        if re.search(r"паспорт", label(text, m.start()), re.I):
            found.append((m.start(), m.end(), True))
    result = []
    for start, end, sure in found:
        own = label(text, start)
        if sure:
            result.append((start, end))
        elif DOC_WORDS.search(own):
            result.append((start, end))
        elif CODE_WORDS.search(own):
            continue
        elif DOC_WORDS.search(wide_left(text, start)):
            result.append((start, end))
        elif any(abs(s - start) < 150 or abs(e - end) < 150 for s, e in contacts if "\n" not in text[min(e, start):max(s, end)]):
            # Номер без подписи в перечислении рядом с другими данными человека.
            result.append((start, end))
    return result


def phone_candidates(text):
    spans = []
    for regex in PHONE_PATTERNS:
        for m in regex.finditer(text):
            if not CODE_WORDS.search(re.sub(r"номер|№", "", label(text, m.start()), flags=re.I)):
                spans.append((m.start(), m.end()))
    for m in LOCAL_PHONE.finditer(text):
        if PHONE_WORDS.search(label(text, m.start())):
            spans.append((m.start(), m.end()))
    return spans

# ------------------------------------------------------------------ адреса


def address_candidates(text, locations):
    def is_city(value, start):
        return value in CITIES or any(s <= start and start + len(value) <= e for s, e in locations)

    spans = []
    for m in ADDRESS_CORE.finditer(text):
        start, end = m.start(), m.end()
        right = RIGHT_CITY.match(text[end:])
        if right and (not right.group("bare") or is_city(right.group("bare"), end + right.start("bare"))):
            end += right.end()
        spans.append((start, end))
        changed = True
        while changed:
            changed = False
            left = text[max(0, start - 60):start]
            for regex in LEFT_PARTS:
                part = regex.search(left)
                if not part:
                    continue
                bare = part.groupdict().get("bare")
                if bare and not is_city(bare, start - len(left) + part.start("bare")):
                    continue
                start -= len(left) - part.start()
                changed = True
                # Каждый шаг расширения тоже кандидат: если длинный вариант задел номер
                # документа или телефон, останется более короткий.
                spans.append((start, end))
                break
    for m in ADDRESS_UNTYPED.finditer(text):
        city = m.group("city")
        if re.match(CITY_MARK, city) or is_city(city, m.start("city")):
            spans.append((m.start(), m.end()))
    for m in ADDRESS_SNT.finditer(text):
        spans.append((m.start(), m.end()))
    return spans

# ------------------------------------------------------------------ имена людей


def quoted_ranges(text):
    return [(m.start(), m.end()) for m in re.finditer(r"«[^»\n]*»|\"[^\"\n]*\"", text)]


def sentence_start(text, start):
    before = text[:start].rstrip(" \t")
    return not before or before[-1] in ".!?\n—-:"


def person_candidates(text, views, ner_spans, tokens):
    found = set()
    for view in views:
        for regex in PERSON_PATTERNS:
            for m in regex.finditer(view):
                found.add((m.start(), m.end(), "rule"))
        for m in TITLE_SURNAME.finditer(view):
            if m.group(1) not in LEXICON:
                found.add((m.start(1), m.end(1), "rule"))
    for regex in PERSON_LOW_PATTERNS:
        for m in regex.finditer(text):
            found.add((m.start(), m.end(), "rule"))
    natasha_per = set()
    for kind, start, end in ner_spans:
        if kind == "PER":
            cleaned = clean_ner_person(text, start, end, tokens)
            if cleaned:
                found.add((*cleaned, "ner"))
                natasha_per.add(cleaned)
    for m in LONE_FIRST.finditer(views[-1]):
        base = LEXICON[m.group()][2]
        if base in COMMON_WORDS and sentence_start(text, m.start()) and (m.start(), m.end()) not in natasha_per:
            continue
        found.add((m.start(), m.end(), "lexicon"))
    informal = text[:1].islower() or len(re.findall(r"(?:^|[.!?]\s+)[а-яё]", text)) > len(re.findall(r"(?:^|[.!?]\s+)[А-ЯЁ]", text))
    if informal:
        for m in LONE_FIRST_LOW.finditer(text):
            found.add((m.start(), m.end(), "lexicon"))
    quotes = quoted_ranges(text)
    result = []
    for start, end, source in found:
        value = text[start:end]
        if re.search(r"[\d@]", value) or any(qs <= start and end <= qe for qs, qe in quotes):
            continue
        if NAMED_AFTER.search(text[max(0, start - 30):start]):
            continue
        # Обращение и должность не входят в имя.
        title = re.match(rf"{TITLE_WORDS}{SEP}|{TITLE}{SEP}", value)
        if title:
            start += title.end()
        if start < end:
            result.append((start, end))
    return result

# ------------------------------------------------------------------ связи упоминаний


def surname_key(word):
    word = word.lower().replace("ё", "е")
    for ending in ("ыми", "ого", "ому", "ой", "ую", "ая", "ым", "ом", "у", "е", "ы", "а", "и", "ю"):
        if word.endswith(ending) and len(word) - len(ending) >= 3:
            word = word[: -len(ending)]
            break
    return word[:-1] if word.endswith(("ий", "ый")) else word


def person_info(value, start, tokens):
    parts = [(m.group(), m.start()) for m in re.finditer(r"[А-ЯЁа-яё]+(?:-[А-ЯЁа-яё]+)*\.?", value)]
    info = {"first": None, "initial": None, "last": None, "gender": None}
    for token, offset in parts:
        word = token.rstrip(".")
        cap = word[:1].upper() + word[1:].lower() if word else word
        if token.endswith(".") and len(word) == 1:
            info["initial"] = info["initial"] or word.upper()
        elif cap in LEXICON and info["first"] is None:
            full, gender, _ = LEXICON[cap]
            info["first"], info["gender"] = full, info["gender"] or gender
        elif re.fullmatch(PATR, cap):
            info["gender"] = info["gender"] or ("f" if re.search(r"(?:вн|чн)(?:а|ы|е|у|ой)$", cap) else "m")
        else:
            info["last"] = surname_key(word)
            natasha_gender = tokens.get(start + offset, (None, None, None))[2]
            # Род по контексту берём только для одиночной фамилии: «Крылова» рядом
            # с инициалами модель нередко читает как мужской род в родительном падеже.
            if info["gender"] is None and natasha_gender and len(parts) == 1:
                info["gender"] = "f" if natasha_gender == "Fem" else "m" if natasha_gender == "Masc" else None
    return info


def link_people(mentions, text, tokens):
    """mentions: список (start, end). Возвращает номер человека для каждого упоминания."""
    infos = [person_info(text[s:e], s, tokens) for s, e in mentions]
    order = sorted(range(len(mentions)), key=lambda i: -sum(v is not None for v in infos[i].values()))
    people, owner = [], {}
    for i in order:
        m = infos[i]
        candidates = []
        for p, person in enumerate(people):
            if m["last"] and person["last"] and m["last"] != person["last"]:
                continue
            if m["gender"] and person["gender"] and m["gender"] != person["gender"]:
                continue
            if m["first"] and person["first"] and m["first"] != person["first"]:
                continue
            # Первая буква имени: из полного имени или из инициала. Разные буквы: разные люди.
            letter_m = (m["first"] or "")[:1] or m["initial"]
            letter_p = (person["first"] or "")[:1] or person["initial"]
            if letter_m and letter_p and letter_m != letter_p:
                continue
            same_last = m["last"] and m["last"] == person["last"]
            same_first = m["first"] and m["first"] == person["first"]
            if same_last or same_first:
                candidates.append(p)
        if len(candidates) == 1:
            p = candidates[0]
            for key, value in m.items():
                people[p][key] = people[p][key] or value
        else:
            people.append(dict(m))
            p = len(people) - 1
        owner[i] = p
    return [owner[i] for i in range(len(mentions))]


# ------------------------------------------------------------------ сборка ответа


def resolve(candidates, text):
    """Убирает пересечения: сначала надёжные типы, затем более длинные фрагменты."""
    ordered = sorted(set(candidates), key=lambda c: (-PRIORITY[c[0]], -(c[2] - c[1]), c[1]))
    chosen = []
    for label_, start, end in ordered:
        if all(end <= s or e <= start for _, s, e in chosen):
            chosen.append((label_, start, end))
    chosen.sort(key=lambda c: c[1])
    # Соседние куски одного имени («Анне Сергеевне» + «Котовой») склеиваются.
    merged = []
    for item in chosen:
        if merged and item[0] == merged[-1][0] == "PERSON" and re.fullmatch(r"[^\S\n]+", text[merged[-1][2]:item[1]] or "x"):
            merged[-1] = ("PERSON", merged[-1][1], item[2])
        else:
            merged.append(item)
    return merged


def detect(text):
    views = [text]
    normalized = case_normalized(text)
    if normalized != text:
        views.append(normalized)
    ner_spans, tokens = natasha_parse(text)
    if normalized != text:
        extra, extra_tokens = natasha_parse(normalized)
        ner_spans += extra
        tokens = {**extra_tokens, **tokens}
    locations = [(s, e) for kind, s, e in ner_spans if kind == "LOC"]

    candidates = [("EMAIL", m.start(), m.end()) for m in rx.EMAIL_RE.finditer(text)]
    candidates += [("PHONE", s, e) for s, e in phone_candidates(text)]
    addresses = []
    for view in views:
        addresses += address_candidates(view, locations)
    candidates += [("ADDRESS", s, e) for s, e in addresses]
    people = person_candidates(text, views, ner_spans, tokens)
    contacts = [(s, e) for label_, s, e in candidates] + people
    candidates += [("DOCUMENT", s, e) for s, e in document_candidates(text, contacts)]
    candidates += [("PERSON", s, e) for s, e in people]

    chosen = resolve(candidates, text)

    # Повторные упоминания уже найденных людей: та же фамилия или то же имя отдельно.
    persons = [(s, e) for label_, s, e in chosen if label_ == "PERSON"]
    known_last = {person_info(text[s:e], s, tokens)["last"] for s, e in persons} - {None}
    extra = []
    for m in re.finditer(r"(?<![\w-])[А-ЯЁ][а-яё]+(?:-[А-ЯЁ][а-яё]+)?\b", text):
        if surname_key(m.group()) in known_last and m.group() not in LEXICON:
            extra.append(("PERSON", m.start(), m.end()))
    if extra:
        quotes = quoted_ranges(text)
        extra = [c for c in extra if not any(qs <= c[1] and c[2] <= qe for qs, qe in quotes)]
        chosen = resolve(chosen + extra, text)

    persons = [(s, e) for label_, s, e in chosen if label_ == "PERSON"]
    owners = dict(zip(persons, link_people(persons, text, tokens)))
    ids, counters, result = {}, {}, []
    for label_, start, end in chosen:
        value = text[start:end]
        key = (label_, owners[(start, end)]) if label_ == "PERSON" else (label_, rx.object_key(label_, value))
        if key not in ids:
            counters[label_] = counters.get(label_, 0) + 1
            ids[key] = f"{label_.lower()}_{counters[label_]}"
        result.append({"label": label_, "start": start, "end": end, "text": value, "entity_id": ids[key]})
    return result
