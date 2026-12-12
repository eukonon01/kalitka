"""Обращение к нейросети. Сюда приходит только уже очищенный запрос."""

import time
import uuid

import httpx


class UpstreamError(Exception):
    def __init__(self, status_code, message):
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def response_object(model, text, upstream="stub"):
    """Минимальный ответ в формате OpenAI Responses API."""
    return {
        "id": "resp_" + uuid.uuid4().hex,
        "object": "response",
        "created_at": int(time.time()),
        "status": "completed",
        "model": model,
        "output": [{
            "type": "message",
            "id": "msg_" + uuid.uuid4().hex,
            "status": "completed",
            "role": "assistant",
            "content": [{"type": "output_text", "text": text, "annotations": []}],
        }],
        "parallel_tool_calls": True,
        "tool_choice": "auto",
        "tools": [],
        "store": False,
        "usage": None,
        "metadata": {"kalitka_upstream": upstream},
    }


class StubUpstream:
    """Локальная заглушка: повторяет очищенный ввод и запоминает последний запрос.

    Нужна для проверки, что наружу уходит только текст с масками.
    """

    name = "stub"

    def __init__(self):
        self.requests = []

    async def create(self, payload):
        self.requests.append(payload)
        texts = []
        if payload.get("instructions"):
            texts.append(payload["instructions"])
        for item in payload["input"]:
            for part in item["content"]:
                texts.append(part["text"])
        return response_object(payload["model"], "Заглушка получила: " + " | ".join(texts))


class OpenAIUpstream:
    """Сервер, совместимый с OpenAI Responses API. Ключ клиента сюда не передаётся."""

    name = "openai"

    def __init__(self, base_url, api_key, timeout=60.0, transport=None):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.client = httpx.AsyncClient(timeout=timeout, transport=transport)

    async def create(self, payload):
        try:
            reply = await self.client.post(
                self.base_url + "/responses", json=payload,
                headers={"Authorization": f"Bearer {self.api_key}"},
            )
        except httpx.HTTPError as exc:
            raise UpstreamError(502, f"Модель недоступна: {type(exc).__name__}") from exc
        if reply.status_code >= 400:
            # Тело ошибки модели не пересылаем: в нём может оказаться текст запроса.
            raise UpstreamError(502, f"Модель вернула ошибку {reply.status_code}")
        return reply.json()

    async def ping(self):
        """Готовность модели: без авторизации запрашиваем список моделей.

        Любой HTTP-ответ означает, что сервер доступен; ошибки сети и таймауты
        делают шлюз неготовым. Ключ и тело ответа в журнал не попадают.
        """
        try:
            reply = await self.client.get(self.base_url + "/models",
                                          headers={"Authorization": f"Bearer {self.api_key}"})
        except httpx.HTTPError as exc:
            return False, f"недоступен ({type(exc).__name__})"
        return True, f"http {reply.status_code}"

    async def close(self):
        await self.client.aclose()
