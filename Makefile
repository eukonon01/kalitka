# Короткие команды для запуска и проверки проекта.
#
#   make help          все команды с пояснениями
#   make install       зависимости (те же версии, что в образе)
#   make run           шлюз на http://127.0.0.1:8000 с заглушкой вместо модели
#   make demo          то же в Docker без ключей и без настоящей модели
#   make test          все проверки: данные, детекторы, шлюз, деплой
#
# Переменные: PYTHON=python3.10 make install; PORT=8080 make run.

PYTHON ?= python
PORT ?= 8000
PIP := $(PYTHON) -m pip
LOCK := deploy/requirements.lock

.DEFAULT_GOAL := help
.PHONY: help install run demo demo-local up down logs test test-data test-service \
        test-deploy validate evaluate leak_check check image clean

help:  ## Показать все команды
	@echo "Kalitka AI — быстрый запуск"
	@echo
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}'
	@echo
	@echo "Подробно: docs/DEPLOYMENT.md"

install:  ## Поставить зависимости для запуска и проверок
	$(PIP) install --upgrade pip
	$(PIP) install --only-binary=:all: --no-binary=docopt -r $(LOCK)
	$(PIP) install pytest "openai>=1.40"

run:  ## Шлюз локально: заглушка модели, любой токен, порт $(PORT)
	KALITKA_UPSTREAM=stub $(PYTHON) -m uvicorn service.app.main:app --host 127.0.0.1 --port $(PORT)

demo:  ## Демонстрация в Docker + страница http://127.0.0.1:8000/demo
	docker compose -f docker-compose.yml -f docker-compose.demo.yml up --build

demo-local:  ## Страница /demo без Docker: заглушка модели, ключ demo-client-token
	KALITKA_DEMO_PAGE=1 $(PYTHON) -m uvicorn service.app.main:app --host 127.0.0.1 --port $(PORT)

up:  ## Стенд в Docker по .env (нужны KALITKA_UPSTREAM_API_KEY и KALITKA_CLIENT_KEYS)
	docker compose up -d --build
	@echo "Проверка: curl -s 127.0.0.1:8000/healthz"

down:  ## Остановить контейнеры
	docker compose down

logs:  ## Журнал шлюза
	docker compose logs -f gateway

test: test-data test-service test-deploy  ## Все проверки подряд

test-data:  ## Валидация корпуса и 46 тестов данных и детекторов
	$(PYTHON) -m evaluation.validate
	$(PYTHON) -m evaluation.validate_hard
	$(PYTHON) -m unittest discover -s tests

test-service:  ## 31 тест шлюза
	$(PYTHON) -m pytest service/tests -q

test-deploy:  ## Проверка файлов деплоя без Docker
	$(PYTHON) -m service.deploy_check

validate:  ## Проверить только корпус и сложную выборку
	$(PYTHON) -m evaluation.validate
	$(PYTHON) -m evaluation.validate_hard

evaluate:  ## Контрольная оценка гибрида на hard_test с порогами кейса
	$(PYTHON) -m evaluation.predict --detector hybrid.detector:detect \
		--data data/hard/hard_test.jsonl --split test --output /tmp/kalitka_pred.jsonl
	$(PYTHON) -m evaluation.evaluate --gold data/hard/hard_test.jsonl \
		--predictions /tmp/kalitka_pred.jsonl --split test \
		--output /tmp/kalitka_metrics --require-thresholds

leak_check:  ## Весь корпус через шлюз и заглушку по сети: ищем утечки
	$(PYTHON) -m service.leak_check --output reports/leak_check

check: test  ## Псевдоним: все проверки

image:  ## Собрать образ шлюза
	docker build -t kalitka-gateway:0.1.0 .

clean:  ## Убрать кэши Python
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
	rm -rf .pytest_cache reports/deploy_check.json
