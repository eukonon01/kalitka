"""Локальная заглушка OpenAI Responses API для изолированной проверки шлюза.

Записывает каждый входящий запрос в JSONL (KALITKA_MOCK_LOG) и отвечает эхом:
возвращает присланные тексты без изменений. Так видно, что именно шлюз отправил
бы настоящей модели, и можно проверить обратную подстановку.
В режиме KALITKA_MOCK_MODE=letter к ответу добавляется фраза с маской после
предлога, чтобы проверить склонение имени.

Запуск из каталога kalitka_dataset: uvicorn service.mock_llm:app --port 9000
"""

import hashlib
import json
import os

from fastapi import FastAPI, Request

from service.app.upstream import response_object

app = FastAPI(title="Kalitka mock LLM")


@app.post("/v1/responses")
async def responses(request: Request):
    body = await request.json()
    auth = request.headers.get("authorization", "")
    record = {"auth_sha256": hashlib.sha256(auth.encode()).hexdigest(), "body": body}
    with open(os.environ.get("KALITKA_MOCK_LOG", "mock_requests.jsonl"), "a", encoding="utf-8") as log:
        log.write(json.dumps(record, ensure_ascii=False) + "\n")
    texts = [part["text"] for item in body.get("input", []) for part in item.get("content", [])]
    answer = "\n\n".join(texts)
    if os.environ.get("KALITKA_MOCK_MODE") == "letter" and "PERSON_1" in answer:
        answer += "\n\nПисьмо подготовлено для PERSON_1."
    return response_object(body.get("model", "mock"), answer, upstream="mock")


@app.get("/health")
async def health():
    return {"status": "ok"}
