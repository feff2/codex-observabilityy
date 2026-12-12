.PHONY: setup build start stop test lint check docker-up docker-down

setup:
	uv sync --frozen
	npm ci --prefix frontend --no-audit --no-fund
	$(MAKE) build

build:
	npm run build --prefix frontend

start:
	@test -f frontend/dist/index.html || { echo 'Сначала выполните make setup'; exit 1; }
	@.venv/bin/python -m observatory.app

stop:
	@.venv/bin/python -m observatory.stop

test:
	.venv/bin/python -m pytest -q

lint:
	.venv/bin/ruff check .
	npm run lint --prefix frontend

check: lint test build

docker-up:
	sh scripts/docker-up.sh

docker-down:
	docker compose down
