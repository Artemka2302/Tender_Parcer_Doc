.PHONY: up start down logs test lint

up:
	docker compose up --build -d

start:
	docker compose up -d

down:
	docker compose down

logs:
	docker compose logs -f api worker

test:
	python -m pytest

lint:
	python -m ruff check src tests

