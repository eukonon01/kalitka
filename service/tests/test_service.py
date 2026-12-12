"""Проверки каркаса шлюза. Запуск из каталога kalitka_dataset: python -m pytest service/tests -q"""

import hashlib
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from service.app.config import Settings
from service.app.main import create_app
from service.app.masking import Masker
from service.app.store import InMemoryMappingStore, MappingTable
from service.app.upstream import OpenAIUpstream, StubUpstream, response_object

PII = ["Анна Петрова", "Анны Петровой", "+7 912 345 67 89", "8 912 345 67 89", "anna@example.com", "45 08 123456",
       "г. Казань, ул. Баумана, д. 5, кв. 12"]
TEXT = ("Напиши письмо для Анны Петровой: почта anna@example.com, тел. 8 912 345 67 89, "
        "паспорт 45 08 123456, адрес г. Казань, ул. Баумана, д. 5, кв. 12.")


@pytest.fixture
def stub():
    return StubUpstream()


@pytest.fixture
def client(stub):
    return TestClient(create_app(settings=Settings(), upstream=stub))


def sent(stub):
    return json.dumps(stub.requests[-1], ensure_ascii=False)


def output_text(reply):
    return reply.json()["output"][0]["content"][0]["text"]


def test_health(client):
    assert client.get("/health").json()["status"] == "ok"


def test_only_masked_text_reaches_model_and_answer_is_restored(client, stub):
    reply = client.post("/v1/responses", json={"model": "m", "instructions": "Клиент Анна Петрова, телефон +7 912 345 67 89.", "input": TEXT})
    assert reply.status_code == 200
    outgoing = sent(stub)
    for value in PII:
        assert value not in outgoing
    assert stub.requests[-1]["store"] is False
    # Одно лицо и один телефон в разных полях и формах получают одну маску.
    assert stub.requests[-1]["instructions"] == "Клиент PERSON_1, телефон PHONE_1."
    assert "для PERSON_1:" in stub.requests[-1]["input"][0]["content"][0]["text"]
    assert "тел. PHONE_1" in outgoing
    restored = output_text(reply)
    assert "Анна Петрова" in restored and "anna@example.com" in restored and "PERSON_" not in restored
    assert reply.headers["x-kalitka-masked"] == "7"


def test_masked_mode_returns_markers(client, stub):
    reply = client.post("/v1/responses", json={"model": "m", "input": TEXT}, headers={"X-Kalitka-Mode": "masked"})
    text = output_text(reply)
    assert "PERSON_1" in text and "Анны Петровой" not in text


def test_message_history_and_tool_descriptions_are_masked(client, stub):
    reply = client.post("/v1/responses", json={
        "model": "m",
        "input": [
            {"role": "user", "content": [{"type": "input_text", "text": "Меня зовут Анна Петрова."}]},
            {"role": "assistant", "content": "Здравствуйте, Анна Петрова!"},
            {"type": "message", "role": "user", "content": "Пришлите договор на anna@example.com"},
        ],
        "tools": [{"type": "function", "name": "send_mail", "description": "Отправить письмо на anna@example.com",
                   "parameters": {"type": "object", "properties": {}}}],
    })
    assert reply.status_code == 200
    outgoing = sent(stub)
    assert "Анна Петрова" not in outgoing and "anna@example.com" not in outgoing
    assert stub.requests[-1]["tools"][0]["description"] == "Отправить письмо на EMAIL_1"
    assert stub.requests[-1]["input"][1]["content"][0] == {"type": "output_text", "text": "Здравствуйте, PERSON_1!"}


@pytest.mark.parametrize("body, param", [
    ({"stream": True}, "stream"),
    ({"store": True}, "store"),
    ({"previous_response_id": "resp_1"}, "previous_response_id"),
    ({"metadata": {"a": "b"}}, "metadata"),
    ({"unknown_field": 1}, "unknown_field"),
    ({"tools": [{"type": "web_search"}]}, "tools[0].type"),
    ({"input": [{"role": "user", "content": [{"type": "input_image", "image_url": "https://x"}]}]}, "input[0].content[0]"),
    ({"input": [{"role": "user", "content": [{"type": "input_file", "file_url": "https://x/a.docx"}]}]}, "input[0].content[0]"),
    ({"input": [{"type": "function_call_output", "call_id": "c1", "output": "{}"}]}, "input[0].type"),
])
def test_unsupported_input_is_rejected_before_model(client, stub, body, param):
    reply = client.post("/v1/responses", json={"model": "m", "input": "Анна Петрова", **body})
    assert reply.status_code == 400
    assert reply.json()["error"]["param"] == param
    assert stub.requests == []


def test_validation_error_does_not_echo_input(client):
    reply = client.post("/v1/responses", json={"input": "Анна Петрова, +7 912 345 67 89"})
    assert reply.status_code == 400
    assert "Анна" not in reply.text and "912" not in reply.text


def test_unknown_markers_are_left_as_is():
    table = MappingTable()
    table.marker_for("PERSON", ["анна петрова"], "Анна Петрова")
    assert Masker.unmask("PERSON_1 и PERSON_2, PERSON_10", table) == "Анна Петрова и PERSON_2, PERSON_10"


def test_restore_puts_name_into_case_after_preposition():
    table = MappingTable()
    table.marker_for("PERSON", ["анна петрова"], "Анна Петрова")
    table.marker_for("PERSON", ["иван петров"], "Иван Петров")
    text = "PERSON_1 просит передать письмо для PERSON_2 и встретиться с PERSON_1. Передайте PERSON_2 привет."
    assert Masker.unmask(text, table) == ("Анна Петрова просит передать письмо для Ивана Петрова и встретиться "
                                          "с Анной Петровой. Передайте Иван Петров привет.")
    assert Masker.unmask(text, table, inflect=False).startswith("Анна Петрова просит передать письмо для Иван Петров")


def test_round_trip_keeps_original_forms(client):
    text = "Отчёт для Анны Петровой подготовлен. С Иваном Петровым согласовано, копия к Ольге Смирновой."
    reply = client.post("/v1/responses", json={"model": "m", "input": text})
    assert output_text(reply) == "Заглушка получила: " + text


def test_each_mention_is_restored_in_its_own_form(client, stub):
    text = "Заявление подал Роман Белов, тел. +7 912 345 67 89. Подпись: Р. С. Белов, номер 8 912 345 67 89."
    reply = client.post("/v1/responses", json={"model": "m", "input": text})
    assert "PERSON_1, тел. PHONE_1. Подпись: PERSON_1, номер PHONE_1." in sent(stub)
    assert output_text(reply) == "Заглушка получила: " + text


def test_mock_llm_logs_requests_and_echoes(tmp_path, monkeypatch):
    from service import mock_llm
    log = tmp_path / "mock.jsonl"
    monkeypatch.setenv("KALITKA_MOCK_LOG", str(log))
    mock = TestClient(mock_llm.app)
    body = {"model": "m", "input": [{"type": "message", "role": "user", "content": [{"type": "input_text", "text": "Привет, PERSON_1"}]}]}
    reply = mock.post("/v1/responses", json=body, headers={"Authorization": "Bearer master"})
    assert reply.json()["output"][0]["content"][0]["text"] == "Привет, PERSON_1"
    saved = json.loads(log.read_text(encoding="utf-8"))
    assert saved["body"] == body and "master" not in json.dumps(saved)


def test_session_keeps_markers_and_is_isolated_between_clients(stub):
    client = TestClient(create_app(settings=Settings(), upstream=stub))
    a = {"Authorization": "Bearer client-a", "X-Kalitka-Session": "s1", "X-Kalitka-Mode": "masked"}
    client.post("/v1/responses", json={"model": "m", "input": "Пишет Анна Петрова, тел. +7 912 345 67 89"}, headers=a)
    client.post("/v1/responses", json={"model": "m", "input": "Это Роман Белов. Анна Петрова в копии, номер +7 912 345 67 89"}, headers=a)
    assert "PERSON_2" in sent(stub) and "Анна" not in sent(stub)
    assert "PERSON_1 в копии, номер PHONE_1" in sent(stub)
    # Другой клиент с тем же идентификатором сессии не получает чужую таблицу.
    b = {"Authorization": "Bearer client-b", "X-Kalitka-Session": "s1"}
    reply = client.post("/v1/responses", json={"model": "m", "input": "Что такое PERSON_1?"}, headers=b)
    assert "Анна Петрова" not in reply.text and "PERSON_1" in output_text(reply)


def test_client_keys_are_enforced(stub):
    client = TestClient(create_app(settings=Settings(client_keys=frozenset({"secret"})), upstream=stub))
    assert client.post("/v1/responses", json={"model": "m", "input": "x"}).status_code == 401
    ok = client.post("/v1/responses", json={"model": "m", "input": "x"}, headers={"Authorization": "Bearer secret"})
    assert ok.status_code == 200


def test_store_ttl_and_capacity():
    now = [0.0]
    store = InMemoryMappingStore(ttl_seconds=10, max_sessions=2, clock=lambda: now[0])
    table = store.get_or_create("t1", "s1")
    table.marker_for("PHONE", ["79123456789"], "+7 912 345 67 89")
    assert store.get_or_create("t1", "s1").original("PHONE_1") == "+7 912 345 67 89"
    assert store.get_or_create("t2", "s1").original("PHONE_1") is None
    now[0] = 11
    assert len(store) == 0 and table.original("PHONE_1") is None  # просроченная таблица очищена
    for i in range(3):
        store.get_or_create("t", f"s{i}")
    assert len(store) == 2


def test_request_without_session_drops_table(client):
    client.post("/v1/responses", json={"model": "m", "input": TEXT})
    assert len(client.app.state.store) == 0


def test_openai_upstream_uses_master_key_and_hides_errors():
    seen = {}

    def handler(request):
        seen["auth"] = request.headers["authorization"]
        seen["body"] = json.loads(request.content)
        if seen["body"]["input"][0]["content"][0]["text"] == "сломай":
            return httpx.Response(500, json={"error": {"message": "echo: сломай"}})
        return httpx.Response(200, json=response_object("m", "Ответ для PERSON_1", upstream="mock"))

    upstream = OpenAIUpstream("http://model.local/v1", "master-key", transport=httpx.MockTransport(handler))
    client = TestClient(create_app(settings=Settings(), upstream=upstream))
    reply = client.post("/v1/responses", json={"model": "m", "input": "Привет, я Анна Петрова"}, headers={"Authorization": "Bearer client-token"})
    assert seen["auth"] == "Bearer master-key"
    assert "Анна" not in json.dumps(seen["body"], ensure_ascii=False)
    # Имя после «для» ставится в родительный падеж.
    assert output_text(reply) == "Ответ для Анны Петровой"
    failed = client.post("/v1/responses", json={"model": "m", "input": "сломай"})
    assert failed.status_code == 502 and "сломай" not in failed.text


def test_official_openai_sdk_works_by_changing_base_url(stub):
    openai = pytest.importorskip("openai")
    http = TestClient(create_app(settings=Settings(), upstream=stub))
    sdk = openai.OpenAI(base_url="http://testserver/v1", api_key="client-token", http_client=http)
    response = sdk.responses.create(model="gpt-4.1-mini", input=TEXT, store=False)
    assert "Анны Петровой" not in sent(stub)
    assert "Анны Петровой" in response.output_text
    with pytest.raises(openai.BadRequestError):
        sdk.responses.create(model="gpt-4.1-mini", input="x", stream=True)


def test_readiness_reports_model_state(stub):
    client = TestClient(create_app(settings=Settings(), upstream=stub))
    assert client.get("/healthz").json() == {"status": "ok", "detector": "hybrid.detector:detect",
                                             "upstream": "stub", "sessions": 0, "strict": False}
    assert client.get("/readyz").json()["status"] == "ready"


def test_readiness_is_unready_when_model_unreachable():
    def handler(request):
        raise httpx.ConnectError("нет сети", request=request)

    upstream = OpenAIUpstream("http://model.local/v1", "master-key", transport=httpx.MockTransport(handler))
    client = TestClient(create_app(settings=Settings(upstream="openai"), upstream=upstream))
    reply = client.get("/readyz")
    assert reply.status_code == 503 and reply.json()["status"] == "unready"
    assert "master-key" not in reply.text


def test_strict_settings_refuse_to_start():
    insecure = Settings(strict=True, upstream="stub", client_keys=frozenset())
    with pytest.raises(RuntimeError, match="KALITKA_STRICT"):
        create_app(settings=insecure)
    secure = Settings(strict=True, upstream="openai", upstream_api_key="key", client_keys=frozenset({"k"}))
    assert create_app(settings=secure).state.settings.strict is True


def test_long_input_is_rejected_before_model(client, stub):
    reply = client.post("/v1/responses", json={"model": "m", "input": "Анна Петрова " * 20000})
    assert reply.status_code == 413
    assert reply.json()["error"]["param"] == "input" and stub.requests == []


def test_logs_have_counts_but_no_personal_data(client, caplog):
    import logging
    with caplog.at_level(logging.INFO, logger="kalitka"):
        client.post("/v1/responses", json={"model": "m", "input": TEXT})
    record = next(r for r in caplog.records if r.name == "kalitka")
    assert record.getMessage() == "запрос замаскирован" and record.fields["masked_by_type"]["PERSON"] == 1
    assert record.fields["tenant"] == hashlib.sha256(b"").hexdigest()[:8]  # только хеш токена
    for value in PII:
        assert value not in caplog.text and value not in json.dumps(record.fields, ensure_ascii=False)


def test_internal_error_does_not_echo_request():
    class Broken:
        name = "broken"

        async def create(self, payload):
            raise ValueError("внутри оказался +7 912 345 67 89")

    client = TestClient(create_app(settings=Settings(), upstream=Broken()), raise_server_exceptions=False)
    reply = client.post("/v1/responses", json={"model": "m", "input": "тел. +7 912 345 67 89"})
    assert reply.status_code == 500 and "912" not in reply.text and reply.json()["error"]["code"] == "internal_error"


def test_demo_page_is_off_by_default():
    client = TestClient(create_app(settings=Settings(), upstream=StubUpstream()))
    assert client.get("/demo").status_code == 404
    assert client.post("/v1/preview", json={"text": "Анна Петрова"}).status_code == 404


def test_demo_page_and_preview_show_masks_only():
    client = TestClient(create_app(settings=Settings(demo_page=True), upstream=StubUpstream()))
    page = client.get("/demo")
    assert page.status_code == 200 and "<!doctype html>" in page.text
    # Страница статическая: мастер-ключ в неё не попадает, а после запроса она не меняется.
    assert "master" not in page.text.lower() or "master-key" not in page.text
    before = page.text

    reply = client.post("/v1/preview", json={"text": TEXT}, headers={"Authorization": "Bearer t"})
    assert reply.status_code == 200
    assert "PERSON_1" in reply.json()["masked"] and "PHONE_1" in reply.json()["masked"]
    # Исходные значения не отдаются даже в ответе предпросмотра.
    for value in PII:
        assert value not in reply.text
    # Таблица предпросмотра не остаётся в памяти.
    assert len(client.app.state.store) == 0
    # Данные запроса не попадают на страницу: она отдаётся одна и та же.
    assert client.get("/demo").text == before


def test_preview_requires_key_and_respects_limit():
    client = TestClient(create_app(settings=Settings(demo_page=True, client_keys=frozenset({"secret"})), upstream=StubUpstream()))
    assert client.post("/v1/preview", json={"text": "Анна Петрова"}).status_code == 401
    ok = client.post("/v1/preview", json={"text": "Анна Петрова"}, headers={"Authorization": "Bearer secret"})
    assert ok.status_code == 200 and "PERSON_1" in ok.json()["masked"]
    long = client.post("/v1/preview", json={"text": "Анна Петрова " * 20000}, headers={"Authorization": "Bearer secret"})
    assert long.status_code == 413
