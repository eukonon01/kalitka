"""Проверка гибридного детектора на строках, которых нет ни в одной выборке. Нужна Natasha."""

import importlib.util
import unittest

HAS_NATASHA = importlib.util.find_spec("natasha") is not None
if HAS_NATASHA:
    from hybrid.detector import detect


def found(text, label=None):
    return [e["text"] for e in detect(text) if label is None or e["label"] == label]


@unittest.skipUnless(HAS_NATASHA, "нужна библиотека natasha: pip install natasha")
class HybridTests(unittest.TestCase):
    def test_same_person_gets_one_id(self):
        # Пример из плана этапа 2: «Иван Иванов... г-н Иванов» получают общий ID.
        result = detect("Вчера звонил Иван Иванов. Г-н Иванов просил перезвонить Ивану в пятницу.")
        people = [e for e in result if e["label"] == "PERSON"]
        self.assertEqual([e["text"] for e in people], ["Иван Иванов", "Иванов", "Ивану"])
        self.assertEqual(len({e["entity_id"] for e in people}), 1)

    def test_spouses_with_same_surname_are_different(self):
        result = detect("Договор подписали Анна Петрова и Иван Петров.")
        ids = [e["entity_id"] for e in result if e["label"] == "PERSON"]
        self.assertEqual(len(ids), 2)
        self.assertNotEqual(ids[0], ids[1])

    def test_amounts_and_dates_stay_untouched(self):
        text = "Счёт на 12 500 руб. от 03.11.2026 оплатил Пётр Сергеевич Малинин в 14:30."
        self.assertEqual(found(text), ["Пётр Сергеевич Малинин"])

    def test_lowercase_and_uppercase_names(self):
        self.assertEqual(found("это маша кротова, мой номер 8 912 000 11 22", "PERSON"), ["маша кротова"])
        self.assertEqual(found("ФИО: ПЕТРОВ ИГОРЬ НИКОЛАЕВИЧ", "PERSON"), ["ПЕТРОВ ИГОРЬ НИКОЛАЕВИЧ"])

    def test_name_with_patronymic_and_lone_first_name(self):
        self.assertEqual(found("Добрый день, Тамара Викторовна! Это Ксения из банка.", "PERSON"),
                         ["Тамара Викторовна", "Ксения"])

    def test_address_with_postal_code_and_city_after_street(self):
        self.assertEqual(found("Проживаю: 450077, г. Уфа, ул. Ленина, д. 3, кв. 5.", "ADDRESS"),
                         ["450077, г. Уфа, ул. Ленина, д. 3, кв. 5"])
        self.assertEqual(found("Офис: ул. Строителей, 8, Казань.", "ADDRESS"), ["ул. Строителей, 8, Казань"])

    def test_codes_that_look_like_documents_or_phones(self):
        self.assertEqual(found("Номер заказа 4508 123456, паспорт 4508 654321.", "DOCUMENT"), ["4508 654321"])
        self.assertEqual(found("Трек-номер 80012345678 пришёл в СМС."), [])
        self.assertEqual(found("СНИЛС 112 233 445 95", "DOCUMENT"), ["112 233 445 95"])

    def test_titles_monuments_and_brands_are_not_people(self):
        self.assertEqual(found("Памятник Пушкину стоит на площади."), [])
        self.assertEqual(found("Купил книгу «Евгений Онегин» и торт «Анна Павлова»."), [])

    def test_fixes_of_version_1_1(self):
        # Ошибки 1.0: «Номер» с заглавной отбрасывал телефон, «от имени» считалось «улицей имени».
        self.assertEqual(found("Номер телефона: 8 912 000 11 22", "PHONE"), ["8 912 000 11 22"])
        self.assertEqual(found("Пишу от имени Олега Смирнова по поводу заказа.", "PERSON"), ["Олега Смирнова"])
        self.assertEqual(found("Встреча в библиотеке имени Горького."), [])

    def test_contract(self):
        from evaluation.common import validate_spans
        text = "Я, Олег Сергеевич Ковалёв, паспорт 45 08 123456, тел. +7 912 345 67 89, oleg@example.com, г. Казань, ул. Баумана, д. 5, кв. 2."
        result = detect(text)
        validate_spans(text, result, "contract")
        self.assertEqual([e["label"] for e in result], ["PERSON", "DOCUMENT", "PHONE", "EMAIL", "ADDRESS"])
        self.assertEqual(detect(""), [])


if __name__ == "__main__":
    unittest.main()
