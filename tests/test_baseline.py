"""Проверка базового детектора на строках, которых нет в корпусе."""

import unittest

from baseline.regex_detector import detect, snils_valid
from evaluation.common import validate_spans


def spans(text, label=None):
    return [e["text"] for e in detect(text) if label is None or e["label"] == label]


class PhoneEmailTests(unittest.TestCase):
    def test_phone_formats(self):
        for phone in ["+7 (912) 345-67-89", "8 912 345 67 89", "+79123456789", "8(912)345-6789", "+7-912-345-67-89"]:
            with self.subTest(phone=phone):
                self.assertEqual(spans(f"Звоните: {phone}.", "PHONE"), [phone])

    def test_phone_like_codes_are_not_phones(self):
        self.assertEqual(spans("Код детали 79123456789, сумма 8 000 ₽.", "PHONE"), [])

    def test_email_without_trailing_punctuation(self):
        self.assertEqual(spans("Пишите на ivan.petrov+news@example.com.", "EMAIL"), ["ivan.petrov+news@example.com"])
        self.assertEqual(spans("Строка item5@rack обозначает артикул."), [])


class DocumentTests(unittest.TestCase):
    def test_snils_checksum(self):
        self.assertTrue(snils_valid("112-233-445 95"))
        self.assertFalse(snils_valid("112-233-445 00"))
        self.assertEqual(spans("Номер 112-233-445 95 указан.", "DOCUMENT"), ["112-233-445 95"])
        self.assertEqual(spans("Номер 112-233-445 00 указан.", "DOCUMENT"), [])
        self.assertEqual(spans("СНИЛС 112-233-445 00", "DOCUMENT"), ["112-233-445 00"])

    def test_passport_and_driver_license(self):
        self.assertEqual(spans("паспорт 45 08 123456, выдан", "DOCUMENT"), ["45 08 123456"])
        self.assertEqual(spans("серия и номер 4508 123456", "DOCUMENT"), ["4508 123456"])
        self.assertEqual(spans("водительское удостоверение 77 ОВ 123456", "DOCUMENT"), ["77 ОВ 123456"])

    def test_code_with_document_format_is_skipped(self):
        self.assertEqual(spans("Артикул 4508 123456 есть на складе.", "DOCUMENT"), [])
        self.assertEqual(spans("Номер накладной: 4508 123456.", "DOCUMENT"), [])


class AddressTests(unittest.TestCase):
    def test_address_variants(self):
        for address in ["г. Казань, ул. Баумана, д. 5, кв. 12",
                        "420111, г. Казань, ул. Баумана, д. 5",
                        "Республика Татарстан, г. Казань, ул. Баумана, 5",
                        "пр-т Победы, д. 10, корп. 2, кв. 5",
                        "город Самара, Ленинский проспект, дом 12"]:
            with self.subTest(address=address):
                self.assertEqual(spans(f"Адрес: {address}. Спасибо.", "ADDRESS"), [address])

    def test_street_named_after_person_is_address_only(self):
        found = detect("Живу: г. Тула, ул. Льва Толстого, д. 3, кв. 7.")
        self.assertEqual([(e["label"], e["text"]) for e in found], [("ADDRESS", "г. Тула, ул. Льва Толстого, д. 3, кв. 7")])

    def test_document_tail_is_not_postal_code(self):
        found = detect("В анкете 45 08 123456, г. Казань, ул. Баумана, д. 5.")
        self.assertEqual([e["label"] for e in found], ["DOCUMENT", "ADDRESS"])


class PersonTests(unittest.TestCase):
    def test_name_orders_and_cases(self):
        cases = {
            "Заявление подал Иванов Иван Иванович.": "Иванов Иван Иванович",
            "Подпись: И.И. Иванов": "И.И. Иванов",
            "Подпись: Иванов И.И.": "Иванов И.И.",
            "Передайте Анне Петровой документы.": "Анне Петровой",
            "Встреча с Сергеем Ивановым завтра.": "Сергеем Ивановым",
            "От Марии Сергеевны Котовой пришло письмо.": "Марии Сергеевны Котовой",
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(spans(text, "PERSON"), [expected])

    def test_title_and_patronymic_without_surname_are_not_names(self):
        self.assertEqual(spans("Заявитель Анна Сергеевна просит перезвонить.", "PERSON"), [])
        self.assertEqual(spans("Доверенность\nАнна Сергеевна", "PERSON"), [])

    def test_repeated_person_gets_one_id(self):
        found = detect("Анна Петрова прислала заявку. Ответ для Анны Петровой готов, подпись А. С. Петрова. Роман Петров в копии.")
        ids = [e["entity_id"] for e in found if e["label"] == "PERSON"]
        self.assertEqual(len(ids), 4)
        self.assertEqual(len(set(ids[:3])), 1)
        self.assertNotEqual(ids[0], ids[3])

    def test_same_phone_in_two_formats_gets_one_id(self):
        found = detect("Телефон +7 (912) 345-67-89, он же 8 912 345 67 89.")
        self.assertEqual(len({e["entity_id"] for e in found}), 1)


class ContractTests(unittest.TestCase):
    def test_output_matches_evaluation_contract(self):
        text = "Я, Олег Сергеевич Ковалёв, паспорт 45 08 123456, тел. +7 912 345 67 89, oleg@example.com, г. Казань, ул. Баумана, д. 5, кв. 2."
        found = detect(text)
        validate_spans(text, found, "contract")
        self.assertEqual([e["label"] for e in found], ["PERSON", "DOCUMENT", "PHONE", "EMAIL", "ADDRESS"])
        self.assertEqual(detect(""), [])

    def test_text_without_personal_data(self):
        self.assertEqual(detect("Версия 2.4.1 вышла 05.11.2026, бюджет 15 000 ₽, давление 12 бар."), [])


if __name__ == "__main__":
    unittest.main()
