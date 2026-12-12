"""Изолированная проверка шлюза по сети: python -m service.leak_check --output reports/leak_check

Поднимает два процесса: заглушку модели (service.mock_llm) и шлюз, который
обращается к ней как к OpenAI-совместимому серверу. Затем отправляет через шлюз
все тексты корпуса и сложной выборки официальным OpenAI SDK (или HTTPX, если SDK
не установлен) и проверяет:

- в запросах к модели нет исходных значений из разметки (полностью или частично);
- суммы, даты и коды из разметки preserve дошли до модели без изменений;
- после обратной подстановки клиент получил ровно свой исходный текст;
- модель видит мастер-ключ сервиса, а не ключ клиента;
- в журнале шлюза нет исходных значений.

Утечка в отчёте означает пропуск детектора: то, что он не нашёл, уходит наружу.
"""

import argparse
import csv
import hashlib
import json
import os
import re
import socket
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
DATASETS = [("corpus", "data/dataset.jsonl"), ("hard", "data/hard/hard_dev.jsonl"), ("hard", "data/hard/hard_test.jsonl")]
CLIENT_KEY, MASTER_KEY = "client-test-key", "master-test-key"


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def start(app, port, env, log_path):
    log = open(log_path, "w", encoding="utf-8")
    process = subprocess.Popen([sys.executable, "-m", "uvicorn", app, "--port", str(port), "--log-level", "info"],
                               cwd=ROOT, env={**os.environ, **env}, stdout=log, stderr=subprocess.STDOUT)
    for _ in range(300):
        try:
            if httpx.get(f"http://127.0.0.1:{port}/health", timeout=1).status_code == 200:
                return process
        except httpx.HTTPError:
            time.sleep(0.2)
    process.terminate()
    raise RuntimeError(f"{app} не запустился, см. {log_path}")


def without_entities(record):
    """Исходный текст, из которого вырезаны все значения из разметки."""
    text, last, parts = record["text"], 0, []
    for entity in sorted(record["entities"], key=lambda e: e["start"]):
        parts.append(text[last:entity["start"]])
        last = entity["end"]
    parts.append(text[last:])
    return " ".join(parts)


def leak_kind(entity, outgoing, base):
    """full: значение ушло к модели целиком; partial: ушло слово или число из 3+ символов.

    Сравнение по количеству: слово считается утечкой, только если в запросе к модели
    его больше, чем в тексте без персональных данных (там оно законно, например «Москва»).
    """
    if outgoing.count(entity["text"]) > base.count(entity["text"]):
        return "full"
    for token in re.findall(r"[^\W_]{3,}", entity["text"]):
        if outgoing.count(token) > base.count(token):
            return "partial"
    return None


def main():
    parser = argparse.ArgumentParser(description="Изолированная проверка шлюза на утечки")
    parser.add_argument("--output", type=Path, default=ROOT / "reports/leak_check")
    parser.add_argument("--detector", default="hybrid.detector:detect")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="kalitka_leak_"))
    mock_port, gate_port = free_port(), free_port()
    mock_log, gate_log = work / "mock_requests.jsonl", work / "gateway.log"
    mock = start("service.mock_llm:app", mock_port, {"KALITKA_MOCK_LOG": str(mock_log)}, work / "mock.log")
    gateway = start("service.app.main:app", gate_port, {
        "KALITKA_UPSTREAM": "openai", "KALITKA_UPSTREAM_BASE_URL": f"http://127.0.0.1:{mock_port}/v1",
        "KALITKA_UPSTREAM_API_KEY": MASTER_KEY, "KALITKA_CLIENT_KEYS": CLIENT_KEY, "KALITKA_DETECTOR": args.detector,
    }, gate_log)
    try:
        try:
            from openai import OpenAI
            sdk = OpenAI(base_url=f"http://127.0.0.1:{gate_port}/v1", api_key=CLIENT_KEY)
            client_name = "openai-python"

            def ask(text):
                return sdk.responses.create(model="mock-model", input=text, store=False).output_text
        except ImportError:
            http = httpx.Client(base_url=f"http://127.0.0.1:{gate_port}/v1", headers={"Authorization": f"Bearer {CLIENT_KEY}"}, timeout=60)
            client_name = "httpx"

            def ask(text):
                reply = http.post("/responses", json={"model": "mock-model", "input": text}).json()
                return reply["output"][0]["content"][0]["text"]

        rows, timings = [], []
        for group, path in DATASETS:
            for line in (ROOT / path).read_text(encoding="utf-8").splitlines():
                record = json.loads(line)
                started = time.perf_counter()
                answer = ask(record["text"])
                timings.append((time.perf_counter() - started) * 1000)
                rows.append((group, record, answer))
        time.sleep(0.5)
        sent = [json.loads(line) for line in mock_log.read_text(encoding="utf-8").splitlines()]
        if len(sent) != len(rows):
            raise RuntimeError(f"Заглушка получила {len(sent)} запросов вместо {len(rows)}")
    finally:
        for process in (gateway, mock):
            process.terminate()
            process.wait(timeout=10)

    master_hash = hashlib.sha256(f"Bearer {MASTER_KEY}".encode()).hexdigest()
    gateway_log = gate_log.read_text(encoding="utf-8")
    leaks, summary = [], {}
    for (group, record, answer), request in zip(rows, sent):
        outgoing = "\n".join(part["text"] for item in request["body"]["input"] for part in item["content"])
        base = without_entities(record)
        stats = summary.setdefault(group, {"texts": 0, "entities": 0, "full_leaks": 0, "partial_leaks": 0,
                                           "preserve_total": 0, "preserve_changed": 0, "round_trip_exact": 0,
                                           "master_key_used": 0, "full_leaks_by_type": {}})
        stats["texts"] += 1
        stats["round_trip_exact"] += answer == record["text"]
        stats["master_key_used"] += request["auth_sha256"] == master_hash
        for item in record["preserve"]:
            stats["preserve_total"] += 1
            stats["preserve_changed"] += item["text"] not in outgoing
        for entity in record["entities"]:
            stats["entities"] += 1
            kind = leak_kind(entity, outgoing, base)
            if kind is None:
                continue
            stats[f"{kind}_leaks"] += 1
            if kind == "full":
                stats["full_leaks_by_type"][entity["label"]] = stats["full_leaks_by_type"].get(entity["label"], 0) + 1
            leaks.append({"id": record["id"], "label": entity["label"], "kind": kind, "text": entity["text"]})
    values = {e["text"] for _, record, _ in rows for e in record["entities"]}
    report = {
        "client": client_name, "detector": args.detector, "requests": len(rows),
        "groups": summary,
        "gateway_log_contains_source_values": sum(v in gateway_log for v in values),
        "client_key_seen_by_model": any(r["auth_sha256"] == hashlib.sha256(f"Bearer {CLIENT_KEY}".encode()).hexdigest() for r in sent),
        "latency_ms_through_gateway": {"p50": round(statistics.median(timings), 1),
                                       "p95": round(sorted(timings)[int(len(timings) * 0.95)], 1)},
        "scope": "Утечка: значение из разметки (full) или его слово либо число от 3 символов (partial) есть в запросе к модели. Это пропуски и неточные границы детектора.",
    }
    (args.output / "summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with (args.output / "leaks.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["id", "label", "kind", "text"])
        writer.writeheader()
        writer.writerows(leaks)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
