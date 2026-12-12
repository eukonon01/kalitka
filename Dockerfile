# Образ шлюза Kalitka AI.
#
#   docker build -t kalitka-gateway:0.1.0 .
#   docker run --rm -p 8000:8000 -e KALITKA_UPSTREAM=openai -e KALITKA_UPSTREAM_API_KEY=... \
#       -e KALITKA_CLIENT_KEYS=... -e KALITKA_STRICT=1 kalitka-gateway:0.1.0
#
# Один процесс uvicorn: таблицы соответствий хранятся в памяти процесса.
# Сборка в два шага: зависимости ставятся до копирования кода, поэтому правка
# кода не переустанавливает natasha и numpy. Тяжёлые модели Natasha (37 МБ)
# лежат в пакете natasha и попадают в образ вместе с ним.

FROM python:3.10-slim AS runtime

# Без .pyc в слое, без буферизации логов, без pip-кэша в образе.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    KALITKA_HOST=0.0.0.0 \
    KALITKA_PORT=8000 \
    KALITKA_WORKERS=1 \
    KALITKA_DETECTOR=hybrid.detector:detect \
    KALITKA_UPSTREAM=stub \
    KALITKA_MAPPING_TTL_SECONDS=900 \
    KALITKA_MAX_SESSIONS=10000 \
    KALITKA_LOG_LEVEL=INFO

WORKDIR /app

# Зависимости отдельным слоем. --only-binary=:all: гарантирует, что в образ не
# попадёт компиляция C-расширений из исходников: под cp310 есть колёса у numpy,
# pydantic-core и остальных. Исключение одно — docopt (зависимость yargy):
# он публикуется только исходником, это чистый Python без сборки.
COPY deploy/requirements.lock ./deploy/requirements.lock
RUN python -m pip install --upgrade pip \
    && python -m pip install --only-binary=:all: --no-binary=docopt -r deploy/requirements.lock \
    && python -c "import natasha, numpy, fastapi, uvicorn, pydantic, httpx, yargy; print('deps ok', numpy.__version__)"

# Только то, что нужно шлюзу в работе: сервис, детекторы и словарь имён.
# Корпус, отчёты, скрипты и тесты остаются в репозитории, но не в образе
# (см. .dockerignore): в контейнере нет персональных данных из датасета.
COPY service/ ./service/
COPY hybrid/ ./hybrid/
COPY baseline/ ./baseline/
COPY docs/ADR-001-mapping-storage.md ./docs/ADR-001-mapping-storage.md
COPY deploy/entrypoint.sh ./deploy/entrypoint.sh
RUN chmod +x ./deploy/entrypoint.sh \
    && useradd --create-home --uid 10001 --shell /usr/sbin/nologin kalitka \
    && chown -R kalitka:kalitka /app
USER kalitka

# Прогрев моделей при старте: healthcheck ждёт до 60 секунд, поэтому первый
# запрос клиента не платит за загрузку Natasha.
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=90s --retries=3 \
    CMD ["python", "-c", "import os,urllib.request; port=os.environ.get('KALITKA_PORT','8000'); urllib.request.urlopen(f'http://127.0.0.1:{port}/healthz', timeout=4).read()"]

ENTRYPOINT ["./deploy/entrypoint.sh"]
