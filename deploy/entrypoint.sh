#!/bin/sh
# Запуск шлюза в контейнере.
#
# Один процесс uvicorn: таблицы соответствий живут в памяти процесса, и при
# нескольких воркерах запрос клиента попадёт в другой процесс, где его масок нет
# (см. docs/ADR-001-mapping-storage.md и docs/DEPLOYMENT.md, раздел «Масштабирование»).
# Поэтому воркеры не плодятся: масштаб — это несколько контейнеров за
# балансировщиком с привязкой клиента к контейнеру.
#
# KALITKA_STRICT=1 заставляет сервис отказаться от старта без ключей клиентов
# и без настоящей модели: так заглушка не уедет на боевой стенд.
set -eu

HOST="${KALITKA_HOST:-0.0.0.0}"
PORT="${KALITKA_PORT:-8000}"
WORKERS="${KALITKA_WORKERS:-1}"

if [ "$WORKERS" != "1" ]; then
    echo "KALITKA_WORKERS=$WORKERS не поддерживается: таблицы соответствий хранятся в памяти процесса." >&2
    exit 1
fi

exec uvicorn service.app.main:app \
    --host "$HOST" \
    --port "$PORT" \
    --workers 1 \
    --no-server-header \
    --proxy-headers \
    --forwarded-allow-ips "${KALITKA_FORWARDED_ALLOW_IPS:-127.0.0.1}" \
    --timeout-keep-alive 15 \
    --timeout-graceful-shutdown 10 \
    --limit-concurrency "${KALITKA_LIMIT_CONCURRENCY:-64}"
