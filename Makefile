UID_GID := $(shell id -u):$(shell id -g)
RUN_TEST := docker compose --profile test run --rm test

.PHONY: setup build up down seed-demo frontend frontend-test test check makemigrations migrate-check benchmark-d5

setup:
	python3 scripts/init_env.py
	./scripts/gen_dev_cert.sh

build:
	docker compose build web

up:
	docker compose up -d --build

down:
	docker compose down

seed-demo:
	./scripts/seed_demo_accounts.sh

frontend:
	cd frontend && npm ci && npm run build

frontend-test:
	cd frontend && npm test

test:
	$(RUN_TEST)

check:
	$(RUN_TEST) python manage.py check

makemigrations:
	docker compose --profile test run --rm --user $(UID_GID) manage python manage.py makemigrations

migrate-check:
	$(RUN_TEST) python manage.py makemigrations --check --dry-run

benchmark-d5:
	$(RUN_TEST) python manage.py benchmark_d5
