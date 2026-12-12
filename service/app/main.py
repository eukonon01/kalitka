"""Каркас шлюза Kalitka AI: POST /v1/responses в профиле OpenAI Responses API.

Что уже работает: приём запроса, поиск ПД подключаемым детектором, замена масками,
вызов модели (заглушка или OpenAI-совместимый сервер), обратная подстановка
или ответ с масками, изоляция таблиц по клиенту, понятные ошибки.
Что появится на следующих этапах: stream (SSE), вызовы функций, вложения TXT/DOCX.

Запуск из каталога kalitka_dataset:
    uvicorn service.app.main:app --port 8000
"""

import hashlib
import hmac
import json
import logging
import os
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from .config import Settings
from .masking import Masker, load_detector
from .store import InMemoryMappingStore
from .upstream import OpenAIUpstream, StubUpstream, UpstreamError

log = logging.getLogger("kalitka")

WARMUP_TEXT = "Прогрев детектора: Анна Петрова, 12 марта, +7 912 345 67 89, Москва."


class JsonFormatter(logging.Formatter):
    """Одна строка JSON на запись: журнал удобно читать в docker logs и сборщиках.

    В записи нет текста запроса и значений из таблиц соответствий: только
    идентификатор клиента в укороченном виде, число масок и служебные поля.
    """

    def format(self, record):
        data = {"ts": round(time.time(), 3), "level": record.levelname, "logger": record.name,
                "message": record.getMessage()}
        data.update(getattr(record, "fields", {}))
        if record.exc_info:
            data["exception"] = record.exc_info[0].__name__
        return json.dumps(data, ensure_ascii=False)


def configure_logging():
    """JSON в журнал, если его ещё никто не настроил; повторный вызов ничего не ломает."""
    root = logging.getLogger()
    if getattr(root, "_kalitka_configured", False):
        return
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root.addHandler(handler)
    root.setLevel(os.environ.get("KALITKA_LOG_LEVEL", "INFO").upper())
    root._kalitka_configured = True


def warmup(masker):
    """Первый проход детектора загружает модели Natasha: 1-2 с и лишние сотни мегабайт.

    Без прогрева первый запрос клиента ждёт загрузки, а при малом лимите памяти
    контейнер может упасть на нём. Прогрев делается один раз при старте.
    """
    started = time.perf_counter()
    masker.detect(WARMUP_TEXT)
    return time.perf_counter() - started


# Поля, которые пересылаются модели без изменений: в них нет свободного текста.
PASSTHROUGH = {"temperature", "top_p", "max_output_tokens", "tool_choice", "parallel_tool_calls", "text", "reasoning", "truncation"}
# Режимы, которые шлюз сознательно не поддерживает (см. матрицу совместимости в README).
REJECTED = {
    "previous_response_id": "История передаётся явно в input; previous_response_id не поддерживается",
    "conversation": "Conversations API не поддерживается, передайте историю в input",
    "background": "Фоновые запросы не поддерживаются",
    "metadata": "metadata не пересылается: поле не проверяется на ПД",
    "prompt": "Шаблоны промптов на стороне OpenAI не поддерживаются",
    "include": "Поле include не поддерживается",
}


class ApiError(Exception):
    def __init__(self, status, message, param=None, code="unsupported_parameter", kind="invalid_request_error"):
        super().__init__(message)
        self.status, self.message, self.param, self.code, self.kind = status, message, param, code, kind


def error_response(status, message, param=None, code=None, kind="invalid_request_error"):
    # Формат ошибок как у OpenAI, чтобы SDK показывал понятное сообщение.
    return JSONResponse(status_code=status, content={"error": {"message": message, "type": kind, "param": param, "code": code}})


class PreviewRequest(BaseModel):
    """Текст для страницы демонстрации: найти ПД, заменить масками, показать результат."""

    text: str


class PreviewResponse(BaseModel):
    masked: str
    counts: dict
    markers: list


class ResponsesRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    model: str
    input: str | list[dict]
    instructions: str | None = None
    tools: list[dict] | None = None
    stream: bool | None = False
    store: bool | None = None


def normalize_input(value):
    """Приводит input к списку сообщений с текстовыми частями."""
    if isinstance(value, str):
        value = [{"role": "user", "content": value}]
    if not value:
        raise ApiError(400, "Пустой input", "input", "invalid_value")
    messages = []
    for i, item in enumerate(value):
        kind = item.get("type", "message")
        if kind != "message":
            raise ApiError(400, f"Элементы input типа {kind!r} пока не поддерживаются: вызовы функций появятся на этапе 3", f"input[{i}].type")
        role = item.get("role")
        if role not in {"user", "assistant", "system", "developer"}:
            raise ApiError(400, f"Неизвестная роль {role!r}", f"input[{i}].role", "invalid_value")
        content = item.get("content")
        if isinstance(content, str):
            content = [{"type": "output_text" if role == "assistant" else "input_text", "text": content}]
        if not isinstance(content, list):
            raise ApiError(400, "content должен быть строкой или списком частей", f"input[{i}].content", "invalid_value")
        parts = []
        for j, part in enumerate(content):
            ptype, param = part.get("type"), f"input[{i}].content[{j}]"
            if ptype in ("input_text", "output_text") and isinstance(part.get("text"), str):
                parts.append({"type": ptype, "text": part["text"]})
            elif ptype == "input_image":
                raise ApiError(400, "Изображения не принимаются: поиск ПД на картинках не поддерживается", param, "unsupported_content")
            elif ptype == "input_file":
                raise ApiError(400, "Файлы появятся на этапе 3: только встроенные TXT и DOCX (file_data); file_url и file_id не принимаются", param, "unsupported_content")
            else:
                raise ApiError(400, f"Тип содержимого {ptype!r} не поддерживается", param, "unsupported_content")
        messages.append({"type": "message", "role": role, "content": parts})
    return messages


def create_app(settings=None, upstream=None, store=None, detect=None):
    """Собирает приложение. Аргументы нужны тестам: ими подменяют модель, хранилище и детектор."""
    settings = settings or Settings.from_env()
    configure_logging()
    problems = settings.problems()
    if settings.strict and problems:
        # В боевом режиме лучше не запуститься, чем принимать запросы без защиты.
        raise RuntimeError("KALITKA_STRICT: небезопасные настройки: " + "; ".join(problems))
    for problem in problems:
        log.warning("настройки: %s", problem)
    masker = Masker(detect or load_detector(settings.detector))
    store = store or InMemoryMappingStore(settings.mapping_ttl_seconds, settings.max_sessions)
    if upstream is None:
        if settings.upstream == "openai":
            upstream = OpenAIUpstream(settings.upstream_base_url, settings.upstream_api_key, settings.upstream_timeout_seconds)
        else:
            upstream = StubUpstream()

    @asynccontextmanager
    async def lifespan(_):
        seconds = warmup(masker)
        log.info("детектор прогрет", extra={"fields": {"detector": settings.detector, "seconds": round(seconds, 3),
                                                      "warmup_is_stub": type(upstream).__name__ == "StubUpstream"}})
        yield
        if hasattr(upstream, "close"):
            await upstream.close()

    app = FastAPI(title="Kalitka AI gateway", version="0.1.0", lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings, app.state.store, app.state.upstream = settings, store, upstream

    @app.exception_handler(ApiError)
    async def api_error(_, exc):
        return error_response(exc.status, exc.message, exc.param, exc.code, exc.kind)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_, exc):
        # Тело запроса в ответ и в журнал не попадает: там могут быть ПД.
        fields = sorted({".".join(str(p) for p in e["loc"][1:]) or "body" for e in exc.errors()})
        return error_response(400, "Неверный запрос, проверьте поля: " + ", ".join(fields), fields[0], "invalid_request")

    @app.exception_handler(UpstreamError)
    async def upstream_error(_, exc):
        return error_response(exc.status_code, exc.message, None, "upstream_error", "api_error")

    @app.exception_handler(Exception)
    async def unexpected_error(_, exc):
        # Внутренняя ошибка: наружу только общий текст, тело запроса в ответ не попадает.
        log.error("внутренняя ошибка %s", type(exc).__name__)
        return error_response(500, "Внутренняя ошибка шлюза", None, "internal_error", "api_error")

    def authenticate(request):
        header = request.headers.get("authorization", "")
        token = header[7:].strip() if header.lower().startswith("bearer ") else ""
        if settings.client_keys and not any(hmac.compare_digest(token, key) for key in settings.client_keys):
            raise ApiError(401, "Неверный ключ клиента", None, "invalid_api_key", "authentication_error")
        # Идентификатор клиента: хеш его токена. Сам токен нигде не хранится.
        return hashlib.sha256(token.encode()).hexdigest()

    @app.get("/health")
    async def health():
        return {"status": "ok", "detector": settings.detector, "upstream": upstream.name, "mapping_store": type(store).__name__}

    @app.get("/healthz")
    async def healthz():
        """Проба живости для Docker и балансировщика: процесс отвечает и модели загружены."""
        return {"status": "ok", "detector": settings.detector, "upstream": upstream.name,
                "sessions": len(store), "strict": settings.strict}

    @app.get("/readyz")
    async def readyz():
        """Проба готовности: проверяет модель, когда шлюз настроен на настоящий сервер.

        Заглушка считается готовной всегда: её нечего проверять по сети.
        """
        if settings.upstream == "openai" and hasattr(upstream, "ping"):
            ok, detail = await upstream.ping()
            if not ok:
                return JSONResponse(status_code=503, content={"status": "unready", "upstream": detail})
            return {"status": "ready", "upstream": detail}
        return {"status": "ready", "upstream": upstream.name}

    if settings.demo_page:
        from fastapi.responses import HTMLResponse
        from .demo_page import DEMO_HTML

        @app.get("/demo", response_class=HTMLResponse)
        async def demo_page():
            # Статическая страница без подстановки данных: ключ вводится в браузере.
            return HTMLResponse(DEMO_HTML)

        @app.post("/v1/preview")
        async def preview(body: PreviewRequest, request: Request):
            """Показать, что уйдёт модели: текст с масками и число замен по типам.

            Исходные значения не возвращаются даже в режиме restore: страница
            демонстрации не должна становиться способом выгрузить чужую таблицу.
            """
            tenant = authenticate(request)
            text = body.text
            if len(text) > settings.max_input_chars:
                raise ApiError(413, f"Слишком длинный текст: {len(text)} символов при пределе "
                                    f"{settings.max_input_chars}", "text", "input_too_long")
            session = uuid.uuid4().hex
            table = store.get_or_create(tenant, session)
            try:
                masked, counts = masker.mask(text, table)
                markers = [{"marker": marker, "label": marker.rsplit("_", 1)[0]}
                           for marker in sorted(table.by_marker,
                                                key=lambda m: (m.rsplit("_", 1)[0], int(m.rsplit("_", 1)[1])))]
                return {"masked": masked, "counts": counts, "markers": markers}
            finally:
                # Таблица предпросмотра живёт один запрос: значения не остаются в памяти.
                store.drop(tenant, session)

    @app.post("/v1/responses")
    async def create_response(body: ResponsesRequest, request: Request):
        tenant = authenticate(request)
        extra = body.model_extra or {}
        for name in extra:
            if name in REJECTED:
                raise ApiError(400, REJECTED[name], name)
            if name not in PASSTHROUGH:
                raise ApiError(400, f"Поле {name} не поддерживается", name)
        if body.stream:
            raise ApiError(400, "Потоковая передача (stream=true) появится на этапе 3", "stream")
        if body.store:
            raise ApiError(400, "Шлюз не хранит ответы: передайте store=false или не указывайте store", "store")
        mode = request.headers.get("x-kalitka-mode", settings.default_mode)
        if mode not in ("restore", "masked"):
            raise ApiError(400, "X-Kalitka-Mode: допустимо restore или masked", "X-Kalitka-Mode", "invalid_value")
        messages = normalize_input(body.input)
        tools = body.tools or []
        for i, tool in enumerate(tools):
            if tool.get("type") != "function":
                raise ApiError(400, f"Инструмент типа {tool.get('type')!r} не поддерживается, только function", f"tools[{i}].type")

        # Без заголовка сессии таблица живёт только на время запроса.
        session_header = request.headers.get("x-kalitka-session")
        session_id = session_header or uuid.uuid4().hex
        table = store.get_or_create(tenant, session_id)
        try:
            payload = {k: extra[k] for k in extra}
            payload.update({"model": body.model, "store": False, "stream": False})
            tools = [dict(tool) for tool in tools]
            # Все пересылаемые текстовые поля: инструкция, сообщения, описания функций.
            slots = []
            if body.instructions:
                slots.append((payload, "instructions", body.instructions))
            for message in messages:
                for part in message["content"]:
                    slots.append((part, "text", part["text"]))
            for tool in tools:
                if isinstance(tool.get("description"), str):
                    slots.append((tool, "description", tool["description"]))
            total = sum(len(value) for _, _, value in slots)
            if total > settings.max_input_chars:
                raise ApiError(413, f"Слишком длинный текст: {total} символов при пределе {settings.max_input_chars}. "
                                    "Сократите input или увеличьте KALITKA_MAX_INPUT_CHARS", "input", "input_too_long")
            started = time.perf_counter()
            masked, counts = masker.mask_many([value for _, _, value in slots], table)
            for (target, key, _), value in zip(slots, masked):
                target[key] = value
            payload["input"] = messages
            if tools:
                payload["tools"] = tools
            # В журнал попадают только количества, без текста запроса.
            log.info("запрос замаскирован", extra={"fields": {
                "tenant": tenant[:8], "masked_by_type": counts, "characters": total, "mode": mode,
                "mask_ms": round((time.perf_counter() - started) * 1000, 1)}})

            try:
                result = await upstream.create(payload)
            except UpstreamError as exc:
                # Тело ответа модели в журнал не попадает: там может быть текст запроса.
                log.warning("модель вернула ошибку", extra={"fields": {"tenant": tenant[:8], "status": exc.status_code}})
                raise
            if mode == "restore":
                for item in result.get("output", []):
                    if item.get("type") == "message":
                        for part in item.get("content", []):
                            if part.get("type") == "output_text":
                                part["text"] = masker.unmask(part["text"], table)
                if isinstance(result.get("instructions"), str):
                    result["instructions"] = masker.unmask(result["instructions"], table)
            headers = {"X-Kalitka-Masked": str(sum(counts.values())),
                       "X-Kalitka-Duration-Ms": str(round((time.perf_counter() - started) * 1000))}
            if session_header:
                headers["X-Kalitka-Session"] = session_header
            return JSONResponse(result, headers=headers)
        finally:
            if not session_header:
                store.drop(tenant, session_id)

    return app


app = create_app()
