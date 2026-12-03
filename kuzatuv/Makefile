# Kuzatuv — раздел 5 ТЗ: make up | down | migrate | seed | test | demo
SHELL := /bin/bash
COMPOSE ?= docker compose
VENV ?= .venv
PY := $(VENV)/bin/python
APP_SERVICES := api worker-collector worker-pipeline sandbox
AUDIT_REQ := .pytest_cache/audit-requirements.txt
# Локальный PaddleOCR (extra ocr, если установлен в .venv): язык распознавания и запуск без проверки источника
# моделей (как в образе с WITH_ML=1). Переопределяются окружением.
export KUZATUV_PADDLE_LANG ?= ru
export PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK ?= True

.PHONY: help env venv venv-ml up down stop db migrate seed demo logs test lint audit pytest typecheck

help: ## список целей
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-10s %s\n", $$1, $$2}'

env: ## создать .env из .env.example (если нет)
	@test -f .env || { cp .env.example .env; echo "Создан .env из .env.example — смените секреты"; }

venv: ## локальное окружение разработки (.venv, основные + dev зависимости)
	uv venv $(VENV) --python 3.12 --seed --allow-existing
	uv pip install --python $(PY) -e ".[dev]"

venv-ml: venv ## + CPU-инференс и запасной OCR (extra ml, ocr) и загрузка весов в локальный кэш
	uv pip install --python $(PY) -e ".[dev,ml,ocr]"
	$(PY) -m kuzatuv.inference.download_weights

up: env ## собрать и поднять весь стек (postgres, migrate, api, воркеры, sandbox) и дождаться /health
	$(COMPOSE) up -d --build
	@echo "Жду /health..."; \
	port=$$(grep -E '^API_HOST_PORT=' .env 2>/dev/null | cut -d= -f2); port=$${port:-8000}; \
	for i in $$(seq 1 60); do \
	  if curl -fsS "http://localhost:$$port/health" >/dev/null 2>&1; then curl -fsS "http://localhost:$$port/health"; echo; exit 0; fi; \
	  sleep 2; \
	done; echo "API не ответил на /health"; $(COMPOSE) ps; exit 1

down: ## остановить и удалить контейнеры стека (данные в volumes сохраняются)
	$(COMPOSE) down

stop: ## остановить приложение, оставив postgres запущенным
	$(COMPOSE) stop $(APP_SERVICES)

db: env ## поднять только postgres и дождаться healthcheck
	$(COMPOSE) up -d --wait postgres

migrate: env ## alembic upgrade heads (в контейнере)
	$(COMPOSE) run --rm --build migrate

seed: env ## загрузить сиды всех модулей (python -m kuzatuv.seed)
	$(COMPOSE) run --rm api python -m kuzatuv.seed

demo: env ## синтетика -> конвейер -> ID дела с наибольшим баллом (в worker-pipeline: он видит БД и песочницу)
	$(COMPOSE) run --rm worker-pipeline python -m kuzatuv.demo

logs: ## логи приложения
	$(COMPOSE) logs -f --tail=100 $(APP_SERVICES)

test: lint audit pytest ## ruff + pip-audit + pytest (раздел 10 ТЗ)

lint: ## ruff
	$(PY) -m ruff check .

audit: ## pip-audit по зафиксированным зависимостям (uv.lock: основные + dev)
	@mkdir -p $(dir $(AUDIT_REQ))
	uv export --frozen --no-hashes --no-emit-project --extra dev --format requirements-txt -o $(AUDIT_REQ) >/dev/null
	$(VENV)/bin/pip-audit --disable-pip --no-deps --progress-spinner off -r $(AUDIT_REQ)

pytest: db ## pytest (уникальная тестовая БД на сессию в общем postgres)
	$(VENV)/bin/pytest -q

typecheck: ## mypy (по возможности, не входит в make test)
	$(VENV)/bin/mypy kuzatuv
