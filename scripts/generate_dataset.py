"""Воспроизводимая сборка синтетического корпуса, версия 1.1. Python 3.10+."""

import csv
import hashlib
import io
import json
import re
import zipfile
from collections import Counter
from pathlib import Path
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parents[1]
TYPES = ("PERSON", "PHONE", "EMAIL", "ADDRESS", "DOCUMENT")

# Для каждого имени указаны именительный, родительный, дательный и винительный падежи.
FIRST = [
    ("Алексей", "Алексея", "Алексею", "Алексея", "m"),
    ("Павел", "Павла", "Павлу", "Павла", "m"),
    ("Дмитрий", "Дмитрия", "Дмитрию", "Дмитрия", "m"),
    ("Илья", "Ильи", "Илье", "Илью", "m"),
    ("Артём", "Артёма", "Артёму", "Артёма", "m"),
    ("Николай", "Николая", "Николаю", "Николая", "m"),
    ("Олег", "Олега", "Олегу", "Олега", "m"),
    ("Роман", "Романа", "Роману", "Романа", "m"),
    ("Виктор", "Виктора", "Виктору", "Виктора", "m"),
    ("Егор", "Егора", "Егору", "Егора", "m"),
    ("Анна", "Анны", "Анне", "Анну", "f"),
    ("Мария", "Марии", "Марии", "Марию", "f"),
    ("Елена", "Елены", "Елене", "Елену", "f"),
    ("Ольга", "Ольги", "Ольге", "Ольгу", "f"),
    ("Наталья", "Натальи", "Наталье", "Наталью", "f"),
    ("Ирина", "Ирины", "Ирине", "Ирину", "f"),
    ("Софья", "Софьи", "Софье", "Софью", "f"),
    ("Дарья", "Дарьи", "Дарье", "Дарью", "f"),
    ("Юлия", "Юлии", "Юлии", "Юлию", "f"),
    ("Вера", "Веры", "Вере", "Веру", "f"),
]
SURNAMES = {
    "dev": ["Белов", "Андреев", "Громов", "Денисов", "Ермаков", "Жуков", "Зотов", "Исаев", "Крылов", "Лебедев", "Морозов", "Никитин", "Орлов", "Павлов", "Романов", "Соколов"],
    "test": ["Воронцов", "Тихонов", "Устинов", "Фомин", "Харитонов", "Чернов", "Шестаков", "Щербаков", "Яковлев", "Власов", "Дорофеев", "Кошелев", "Мельников", "Савельев", "Тарасов", "Филатов"],
}
CITIES = ["Ясноград", "Берегорск", "Озеролесье", "Луговец", "Кедроград", "Речнолесье"]
STREETS = ["Рябиновая", "Тихая", "Сиреневая", "Кедровая", "Луговая", "Заречная", "Облачная"]
LICENSE_LETTERS = "АВЕКМНОРСТУХ"


def profile(n, split):
    first = FIRST[n % len(FIRST)]
    surname = SURNAMES[split][(n // len(FIRST)) % len(SURNAMES[split])]
    female = first[4] == "f"
    last = [surname + ("а" if female else ""), surname + ("ой" if female else "а"), surname + ("ой" if female else "у"), surname + ("у" if female else "а")]
    patronymic = ["Сергеевна", "Сергеевны", "Сергеевне", "Сергеевну"] if female else ["Сергеевич", "Сергеевича", "Сергеевичу", "Сергеевича"]
    result = {}
    for i, case in enumerate(["nom", "gen", "dat", "acc"]):
        result["name" if i == 0 else "name_" + case] = first[i] + " " + last[i]
        result["full" if i == 0 else "full_" + case] = first[i] + " " + patronymic[i] + " " + last[i]
    result["surname"] = last[0]
    result["initials"] = first[0][0] + ". С. " + last[0]
    tail = f"{n + (100000 if split == 'test' else 200000):07d}"
    result["phone"] = [f"+7 (000) {tail[:3]}-{tail[3:5]}-{tail[5:]}", f"8 000 {tail[:3]} {tail[3:5]} {tail[5:]}", "+7000" + tail, "8(000)" + tail[:3] + "-" + tail[3:]][n % 4]
    result["phone_alt"] = "+7-000-" + tail[:3] + "-" + tail[3:5] + "-" + tail[5:]
    # Название выборки в адрес не попадает, чтобы значение не подсказывало split.
    result["email"] = f"user.{n}@example.com" if n % 2 else f"member_{n}+news@example.org"
    city, street = CITIES[n % len(CITIES)], STREETS[(n // 3) % len(STREETS)]
    house, flat = n % 90 + 1, n % 75 + 1
    result["address"] = [f"г. {city}, ул. {street}, д. {house}, кв. {flat}", f"город {city}, улица {street}, дом {house}, квартира {flat}", f"г. {city}, ул. {street}, {house}, кв. {flat}"][n % 3]
    serial = f"{n + 1000:06d}"
    result["passport"] = f"99 00 {serial}"
    # Водительское удостоверение старого образца: регион, две буквы, шесть цифр.
    letters = LICENSE_LETTERS[n % 12] + LICENSE_LETTERS[(n // 12) % 12]
    result["document"] = [f"99 00 {serial}", f"9900 {serial}", f"99 {letters} {serial}"][n % 3]
    result["snils"] = snils(n)
    return result


def snils(n):
    """Вымышленный СНИЛС с правильной контрольной суммой."""
    base = 112_233_445 + (n * 7_654_321) % 777_000_000
    while re.search(r"(\d)\1\1", f"{base:09d}"):
        base += 1
    digits = f"{base:09d}"
    total = sum(int(d) * (9 - i) for i, d in enumerate(digits))
    check = total if total < 100 else 0 if total in (100, 101) else total % 101
    check = 0 if check == 100 else check
    return f"{digits[:3]}-{digits[3:6]}-{digits[6:]} {check:02d}"


# Поля p1/p2 — разные люди; # — фрагмент, который нельзя обезличивать.
# Шаблонные семейства разделены до подстановки значений.
DEV = [
    ("letter", "Добрый день! Меня зовут {p1:name}. Для оформления пропуска передаю телефон {p1:phone} и почту {p1:email}. Мой адрес: {p1:address}. Номер документа: {p1:document}. Стоимость пропуска {#amount}."),
    ("letter", "Прошу направить договор {p1:name_dat}. Контакт получателя: {p1:phone}, {p1:email}. Адрес доставки: {p1:address}; документ получателя {p1:document}. Срок доставки — {#date}."),
    ("letter", "От {p1:full_gen} поступило заявление. Указаны адрес {p1:address}, телефон {p1:phone}, email {p1:email} и документ {p1:document}. Ответ нужен в течение {#count} рабочих дней."),
    ("letter", "Здравствуйте! Исправьте карточку клиента {p1:full_gen}. Верные сведения: {p1:email}; {p1:phone}; {p1:address}; паспорт {p1:passport}; СНИЛС {p1:snils}. Номер заявки {#order}."),
    ("letter", "Подтверждаю участие. Участник: {p1:name}. Для обратной связи: {p1:email}, {p1:phone}. Для договора: {p1:address}, документ {p1:document}. Сумма участия — {#amount}."),
    ("letter", "Передайте, пожалуйста, {p1:name_dat} следующую информацию: номер документа {p1:document} проверен. В карточке сохранены {p1:phone}, {p1:email} и {p1:address}. Для {p1:name_gen} согласован тариф {#amount}."),
    ("letter", "Тема: изменение адреса\nЗаявитель {p1:full} просит использовать {p1:address}. Почта заявителя {p1:email}, телефон {p1:phone}, документ {p1:document}. Время обработки {#time}."),
    ("letter", "В ответ на обращение {p1:name_gen} сообщаем: карточка {#order} обновлена. Записаны {p1:address}, {p1:phone}, {p1:email}, удостоверение {p1:document}. Предоплата {#amount} остаётся прежней."),
    ("letter", "Пригласите {p1:name_acc} на выдачу оборудования. Данные для проверки: {p1:document}, {p1:phone}, {p1:email}, {p1:address}. Артикул устройства {#doclike}."),
    ("letter", "Резерв оформлен для {p1:full_gen}. Телефон для уведомлений — {p1:phone}; почта — {p1:email}. В заявке указаны {p1:address} и документ {p1:document}. Количество мест: {#count}."),
    ("document", "Заявление\nЯ, {p1:full}, прошу оформить возврат {#amount}. Документ {p1:document}. Адрес заявителя {p1:address}. Телефон {p1:phone}. Электронная почта {p1:email}."),
    ("document", "Карточка клиента\nФИО: {p1:full}\nПаспорт: {p1:passport}\nСНИЛС: {p1:snils}\nПроживание: {p1:address}\nТелефон: {p1:phone}\nПочта: {p1:email}\nБаланс: {#amount}."),
    ("document", "Акт передачи № {#order}. Получатель {p1:name}, документ {p1:document}. Место передачи {p1:address}. Уведомление отправить на {p1:email}, при необходимости позвонить {p1:phone}. Оборудование {#sku}, номер накладной {#doclike}."),
    ("document", "Доверенность\n{p1:full} поручает {p2:name_dat} получить документы. Адрес доверителя {p1:address}, документ {p1:document}, контакты {p1:phone} и {p1:email}. Доверенность действует до {#date}."),
    ("document", "Лист регистрации: {p1:full}; адрес — {p1:address}; документ — {p1:document}; связь — {p1:phone}; email — {p1:email}. Повторная запись: {p1:initials}. Стоимость услуги {#amount}."),
    ("document", "Договор на обслуживание\nЗаказчик {p1:full}, адрес {p1:address}, документ {p1:document}. Контакты {p1:phone} и {p1:email}. Исполнитель принимает заявку {#order} на сумму {#amount}. Подпись заказчика: {p1:initials}."),
    ("document", "Анкета на получение доступа\nПосетитель {p1:name}, телефон {p1:phone}, почта {p1:email}. Документ {p1:document}, СНИЛС {p1:snils}, адрес {p1:address}. Заявленный код товара {#sku}; дата посещения {#date}."),
    ("document", "Запрос на справку от {p1:full_gen}. Адрес ответа {p1:address}. Контакты: {p1:email}; {p1:phone}. Для проверки личности — {p1:document}. Заявленная сумма {#amount}."),
    ("document", "Ведомость получателей. Получатель 1 — {p1:name}, документ {p1:document}, адрес {p1:address}, телефон {p1:phone}, email {p1:email}. Получатель 2 — {p2:name}, телефон {p2:phone}. Номер партии {#order}."),
    ("document", "Обращение № {#order}\nФИО {p1:full}; почта {p1:email}; телефон {p1:phone}; место проживания {p1:address}; паспорт {p1:passport}; СНИЛС {p1:snils}. Просьба передать ответ {p1:name_dat}."),
    ("interview", "Интервьюер: Представьтесь и оставьте контакты.\nУчастник: {p1:name}. Телефон {p1:phone}, почта {p1:email}.\nИнтервьюер: Адрес и номер документа?\nУчастник: {p1:address}, {p1:document}. На услугу потрачено {#amount}."),
    ("interview", "Модератор: Подтвердите анкету.\nУчастник: {p1:full}; {p1:document}; {p1:snils}; {p1:address}; {p1:phone}; {p1:email}.\nМодератор: Спасибо. В записи имя сокращено как {p1:initials}, длительность — {#count} мин."),
    ("interview", "Оператор: Назовите данные заявки.\nКлиент: Меня зовут {p1:full}. В анкете {p1:document}, {p1:address}. Связаться можно по {p1:phone} или {p1:email}.\nОператор: Вижу заказ {#order} на {#amount}."),
    ("interview", "Ведущий: Куда направить результаты?\nУчастник: Я {p1:name}, направьте на {p1:email}. По телефону {p1:phone} уточню детали. Адрес {p1:address}, номер документа {p1:document}.\nВедущий: Длительность встречи — {#count} мин."),
    ("interview", "Сотрудник: Карточка принадлежит {p1:name_dat}?\nПосетитель: Да, данные такие: {p1:phone}, {p1:email}, {p1:address}, {p1:document}.\nСотрудник: Для {p1:name_gen} назначена встреча {#date} в {#time}."),
    ("interview", "Администратор: Кого записать?\nКлиент: {p1:name_acc}. Телефон {p1:phone}, адрес {p1:address}, почта {p1:email}, паспорт {p1:passport}, СНИЛС {p1:snils}.\nАдминистратор: Принято. Цена {#amount}, код услуги {#sku}."),
    ("letter", "Ответьте {p1:name_dat} по адресу {p1:email}. В теме укажите заявку {#order} и сумму {#amount}. Срок {#date}."),
    ("document", "В списке ответственных: {p1:full} и {p2:full}. Первая запись сокращена как {p1:initials}. Контакты: {p1:phone} и {p2:phone}. Всего участников {#count}."),
    ("interview", "Оператор: Повторите номер.\nКлиент: {p1:phone}. В другой записи он указан как {p1:phone_alt}.\nОператор: Почта?\nКлиент: {p1:email}. Код заказа {#order}."),
    ("document", "Проверка документов: {p1:document} — у {p1:name_gen}, {p2:document} — у {p2:name_gen}. СНИЛС второго заявителя {p2:snils}. Размер пошлины {#amount}; дата проверки {#date}."),
    ("letter", "Для доставки используйте {p1:address}. Повторяю адрес без изменений: {p1:address}. Получатель {p1:name}, связь {p1:phone}. Номер товара {#sku}."),
    ("letter", "В письме {p1:name_gen} указаны {p1:email} и {p2:email}. Первый адрес принадлежит {p1:name_dat}, второй — {p2:name_dat}. Сумма двух платежей {#amount}."),
    ("document", "Приложение к заявке {#order}: контакт {p1:full}; проживание {p1:address}; удостоверение {p1:document}. Дата выдачи оборудования {#date}."),
    ("interview", "Вопрос: Как вас представить в отчёте?\nОтвет: {p1:full}. Можно сократить до {p1:initials}. Возраст (полных лет): {#age}. Встреча в {#time}."),
    ("letter", "Коллеги, пришлите инструкцию по модели {#sku} в количестве {#count} экз. Цена партии {#amount}. Плановый срок {#date}. Контактные данные не передавались."),
    ("document", "Складская ведомость: артикул {#sku}, партия {#order}, количество {#count}, сумма {#amount}. Последовательность {#digits} — код детали, а не телефон. Код поставщика {#doclike}."),
    ("interview", "Вопрос: Сколько длилось ожидание?\nОтвет: {#count} мин. Дату {#date} помню, личные сведения сообщать не буду. Оценка сервиса — {#rating} из десяти."),
    ("letter", "Письмо без подписи. Обновление версии {#version} назначено на {#date}. Бюджет {#amount}, номер сборки {#order}. Строка {#pseudo_email} обозначает артикул."),
    ("document", "Таблица испытаний: давление {#pressure}, температура {#temperature}, измерение {#decimal}. Последовательность {#digits} указана на упаковке как артикул. Номер стенда {#doclike}."),
    ("interview", "Модератор: Сегодня обсуждаем интерфейс без регистрации.\nОтвет: Нужны кнопки в количестве {#count}, таймер {#time} и тариф {#amount}. Имен и контактов в записи нет."),
]

TEST = [
    ("letter", "Тема: повторная отправка уведомления\nПервый конверт не дошёл. Данные адресата: {p1:name}; {p1:address}; {p1:document}. Уточнения приму по {p1:email} или {p1:phone}. Повторная отправка стоит {#amount}."),
    ("letter", "При согласовании поездки потерялись реквизиты. Восстанавливаю: путешественник {p1:full}, связь {p1:phone}, электронный адрес {p1:email}, место проживания {p1:address}, удостоверение {p1:document}, СНИЛС {p1:snils}. Номер брони {#order}."),
    ("letter", "В архив требуется вложить сведения для {p1:name_gen}: {p1:document}; {p1:address}; {p1:email}; {p1:phone}. Пожалуйста, передайте {p1:name_dat} подтверждение к {#date}. Артикул папки {#sku}."),
    ("document", "Запись на заселение\nГость — {p1:full}\nРеквизит удостоверения — {p1:document}\nСНИЛС — {p1:snils}\nДомашний адрес — {p1:address}\nСредства связи — {p1:phone}; {p1:email}\nСтоимость проживания — {#amount}."),
    ("document", "Опись вложения {#order}. Отправитель {p1:name}; обратный адрес {p1:address}; подтверждающий документ {p1:document}. Уточнить состав можно: {p1:phone}, {p1:email}. Вес {#weight}, объявленная стоимость {#amount}. Номер ячейки хранения {#doclike}."),
    ("document", "Служебная записка об исправлении\nВместо старой карточки использовать: {p1:full}, {p1:phone}, {p1:email}, {p1:address}, {p1:document}, {p1:snils}. Записку передать {p1:name_dat}. Срок исполнения {#date}."),
    ("document", "Протокол согласования доступа\nПо заявке {#order} зарегистрирован посетитель {p1:full}. Предъявлен документ {p1:document}. Указанное проживание: {p1:address}. Для оповещения: {p1:email}, {p1:phone}. Время допуска {#time}."),
    ("interview", "Исследователь: Вы подавали заявку на возврат?\nРеспондент: Да, на имя {p1:name_gen}. Оставлял {p1:email}, {p1:phone}, {p1:address} и документ {p1:document}.\nИсследователь: Уточняем сумму {#amount}, номер позиции {#sku}."),
    ("interview", "Диспетчер: Сверим данные перед выездом.\nАбонент: {p1:full}, живу по адресу {p1:address}. Связь: {p1:phone}, {p1:email}. Номер удостоверения {p1:document}.\nДиспетчер: Выезд {#date}, стоимость {#amount}."),
    ("interview", "Консультант: На кого оформлена подписка?\nПользователь: На {p1:name_acc}, документ {p1:document}. В профиле стоят {p1:address}, {p1:email} и {p1:phone}.\nКонсультант: В обращении записано {p1:initials}. Тариф {#amount}."),
    ("letter", "Нужна справка о выдаче для {p1:full_gen}. Для поиска записи передаю {p1:document} и СНИЛС {p1:snils}; обратная связь {p1:email}, {p1:phone}; адрес {p1:address}. В справке сохранить сумму {#amount} и дату {#date}."),
    ("document", "Лист сверки перед отправкой\nОсновной получатель {p1:name}: {p1:document}, {p1:address}, {p1:phone}, {p1:email}. Резервный контакт {p2:name}: {p2:phone}, {p2:email}. Отправление {#order}, количество коробок: {#count}."),
    ("interview", "Специалист: Для кого нужен результат?\nОтвет: Для {p1:name_gen}. Повторю: {p1:name}, почта {p1:email}. Вторую копию пришлите {p2:name_dat} на {p2:email}. Код операции {#order}."),
    ("document", "Список разрешённых звонков\n{p1:full}: {p1:phone}; тот же номер в другом формате: {p1:phone_alt}.\n{p2:full}: {p2:phone}.\nПродолжительность звонка — {#count} мин.; код аппарата {#digits}."),
    ("letter", "Маршрут курьера: первая точка — {p1:address}, получатель {p1:name}; вторая — {p2:address}, получатель {p2:name}. Проверка по документам {p1:document} и {p2:document}. Страховой номер второго получателя: {p2:snils}. Доплата за маршрут {#amount}."),
    ("interview", "Архивариус: Какую запись поднять?\nЗаявитель: Документ {p1:document}, на имя {p1:full_gen}. Адрес из записи {p1:address}.\nАрхивариус: Зафиксировал {p1:initials}. Номер архивной коробки {#order}, год описи {#year}."),
    ("letter", "Просим уточнить коммерческое предложение: артикул {#sku}, код {#digits}, номер спецификации {#doclike}, сумма {#amount}. Фрагмент {#pseudo_email} в каталоге является обозначением комплекта. Реквизиты покупателей отсутствуют."),
    ("document", "Выписка из журнала оборудования\nВерсия {#version}; номер узла {#order}; напряжение {#voltage}; счётчик {#count}. Дата испытания {#date}. Значение {#digits} — серийный код, не контакт. Инвентарный номер {#doclike}."),
    ("interview", "Ведущий: Расскажите об очереди без личных сведений.\nГость: На табло был номер {#order}, ожидание — {#count} мин., часы показывали {#time}. Сумма заказа {#amount}."),
    ("document", "План закупок: изделия {#sku}, количество {#count}, общий бюджет {#amount}. Размер упаковки {#decimal}, вес {#weight}. Код партии {#digits}. Номер договора поставки {#doclike}. Ответственные и адреса в этом листе не указаны."),
]

TOKEN = re.compile(r"\{(?:(p[12]):([a-z_]+)|#([a-z_]+))\}")


def build_text(template, profiles, vals):
    chunks, entities, preserve = [], [], []
    length, last = 0, 0
    for match in TOKEN.finditer(template):
        literal = template[last:match.start()]
        chunks.append(literal)
        length += len(literal)
        person, field, protected = match.groups()
        value = vals[protected] if protected else profiles[person][field]
        start = length
        chunks.append(value)
        length += len(value)
        if protected:
            preserve.append({"start": start, "end": length, "text": value, "kind": protected})
        else:
            label = "PERSON" if field.startswith(("name", "full")) or field in {"surname", "initials"} else "PHONE" if field.startswith("phone") else "DOCUMENT" if field in {"passport", "snils"} else field.upper()
            # СНИЛС и паспорт одного человека: разные объекты одного типа.
            object_id = person if label == "PERSON" else person + ":" + ("snils" if field == "snils" else label.lower())
            entities.append({"start": start, "end": length, "text": value, "label": label, "entity_id": object_id, "person_id": person})
        last = match.end()
    chunks.append(template[last:])
    return "".join(chunks), entities, preserve


DOCX_TIME = (2026, 11, 2, 12, 0, 0)
W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def docx_bytes(text, title, creator):
    """Минимальный DOCX без сторонних библиотек; одинаковый результат при каждой сборке.

    Каждая строка текста становится абзацем, а абзац разбит на два фрагмента (run),
    как это часто бывает в файлах Word. Текст документа читается как абзацы через \\n.
    В поле «Автор» записано ФИО из примера: шлюз не должен пересылать метаданные.
    """
    paragraphs = []
    for line in text.split("\n"):
        cut = len(line) // 2
        runs = "".join(f'<w:r><w:t xml:space="preserve">{escape(part)}</w:t></w:r>' for part in (line[:cut], line[cut:]) if part)
        paragraphs.append(f"<w:p>{runs}</w:p>")
    head = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
    parts = {
        "[Content_Types].xml": head + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
            '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
            '<Override PartName="/docProps/app.xml" ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>'
            '</Types>',
        "_rels/.rels": head + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
            '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties" Target="docProps/app.xml"/>'
            '</Relationships>',
        "word/document.xml": head + f'<w:document xmlns:w="{W_NS}"><w:body>' + "".join(paragraphs) + "<w:sectPr/></w:body></w:document>",
        "docProps/core.xml": head + '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
            f"<dc:title>{escape(title)}</dc:title><dc:creator>{escape(creator)}</dc:creator>"
            '<dcterms:created xsi:type="dcterms:W3CDTF">2026-11-02T12:00:00Z</dcterms:created>'
            '<dcterms:modified xsi:type="dcterms:W3CDTF">2026-11-02T12:00:00Z</dcterms:modified></cp:coreProperties>',
        "docProps/app.xml": head + '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties">'
            "<Application>Kalitka dataset generator</Application></Properties>",
    }
    buffer = io.BytesIO()
    # Без сжатия и с фиксированным временем, чтобы контрольные суммы не зависели от zlib.
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_STORED) as archive:
        for name, content in parts.items():
            info = zipfile.ZipInfo(name, DOCX_TIME)
            info.create_system = 3
            info.external_attr = 0o644 << 16
            archive.writestr(info, content.encode("utf-8"))
    return buffer.getvalue()


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    data = ROOT / "data"
    (data / "files").mkdir(parents=True, exist_ok=True)
    for old in [*(data / "files").glob("*.txt"), *(data / "files").glob("*.docx")]:
        old.unlink()
    records, file_ids = [], set()
    for split, templates in [("dev", DEV), ("test", TEST)]:
        for t, (genre, template) in enumerate(templates):
            for variant in range(5):
                index = len(records) + 1
                seed = index * 7
                profiles = {"p1": profile(seed, split), "p2": profile(seed + 11, split)}
                vals = {
                    "amount": f"{1200 + index * 37:,}".replace(",", " ") + ",50 ₽",
                    "date": f"{index % 27 + 1:02d}.{index % 12 + 1:02d}.2026",
                    "count": str(index % 4 + 2), "age": str(21 + index % 40),
                    "time": f"{9 + index % 10:02d}:{(index * 7) % 60:02d}",
                    "order": f"ЗК-{4100 + index}", "sku": f"АК-{index:04d}-R2",
                    "digits": f"7900{index + 1000000:07d}",
                    "pseudo_email": f"item{index}@rack", "rating": str(6 + index % 5),
                    "version": f"2.{index % 10}.{index % 17}", "pressure": f"{10 + index % 6} бар",
                    "temperature": f"{20 + index % 8} °C", "decimal": f"{index % 7 + 1},25 м",
                    "weight": f"{index % 3 + 1},5 кг", "voltage": "220 В", "year": "2025",
                    # Код в формате серии и номера паспорта, но не документ.
                    "doclike": f"{4500 + (index * 37) % 500:04d} {(index * 7919 + 13) % 1000000:06d}",
                }
                text, entities, preserve = build_text(template, profiles, vals)
                sample_id = f"sample_{index:04d}"
                tags = []
                if not entities:
                    tags.append("no_pii")
                if any(x in template for x in ["_gen}", "_dat}", "_acc}"]):
                    tags.append("name_inflection")
                if len(entities) > len({e["entity_id"] for e in entities}):
                    tags.append("repeated_entity")
                if any(e["person_id"] == "p2" for e in entities):
                    tags.append("multiple_people")
                if "{#digits}" in template or "{#pseudo_email}" in template:
                    tags.append("contact_like_product_code")
                if "{#doclike}" in template:
                    tags.append("document_like_code")
                tags.append("useful_values")
                record = {"id": sample_id, "text": text, "entities": entities, "preserve": preserve,
                          "split": split, "genre": genre, "template_id": f"{split}_{t + 1:02d}",
                          "tags": tags, "source": "synthetic", "file_path": None}
                # 20 файлов разработки и 10 контрольных из разных семейств; половина в DOCX.
                if variant == 0 and t < (20 if split == "dev" else 10):
                    suffix = "docx" if t % 2 else "txt"
                    record["file_path"] = f"data/files/{sample_id}.{suffix}"
                    if suffix == "docx":
                        (ROOT / record["file_path"]).write_bytes(docx_bytes(text, sample_id, profiles["p1"]["full"]))
                    else:
                        (ROOT / record["file_path"]).write_text(text, encoding="utf-8", newline="")
                    file_ids.add(sample_id)
                records.append(record)
    jsonl = data / "dataset.jsonl"
    jsonl.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in records), encoding="utf-8")
    (data / "dataset.json").write_text(json.dumps(records, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with (data / "registry.csv").open("w", encoding="utf-8", newline="") as f:
        columns = ["id", "source", "format", "split", "file_path", "genre", "template_id", "entity_count", "text_sha256"]
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        for row in records:
            writer.writerow({k: row.get(k) or "" for k in columns} | {
                "format": row["file_path"].rsplit(".", 1)[1] if row["file_path"] else "record", "entity_count": len(row["entities"]),
                "text_sha256": hashlib.sha256(row["text"].encode("utf-8")).hexdigest(),
            })
    stats = {}
    for split in ["dev", "test"]:
        subset = [r for r in records if r["split"] == split]
        stats[split] = {
            "examples": len(subset), "files": sum(bool(r["file_path"]) for r in subset),
            "file_formats": dict(sorted(Counter(r["file_path"].rsplit(".", 1)[1] for r in subset if r["file_path"]).items())),
            "negative_examples": sum(not r["entities"] for r in subset),
            "templates": len({r["template_id"] for r in subset}),
            "entity_mentions": dict(Counter(e["label"] for r in subset for e in r["entities"])),
            "distinct_entities": {label: sum(len({e["entity_id"] for e in r["entities"] if e["label"] == label}) for r in subset) for label in TYPES},
            "tags": dict(Counter(tag for r in subset for tag in r["tags"])),
        }
    files = [jsonl, data / "dataset.json", data / "registry.csv", *sorted([*(data / "files").glob("*.txt"), *(data / "files").glob("*.docx")])]
    manifest = {"schema_version": "1.0", "dataset_version": "1.1", "created_on": "2026-11-02", "generator": "scripts/generate_dataset.py",
                "generation": "deterministic templates; no external corpora or API calls", "entity_types": list(TYPES),
                "examples": len(records), "stats": stats,
                "sha256": {str(p.relative_to(ROOT)): digest(p) for p in files}}
    (data / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"examples": len(records), "stats": stats}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
