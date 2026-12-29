.DEFAULT_GOAL := help
COMPOSE := docker compose
RUN := $(COMPOSE) exec web
MANAGE := $(RUN) python app/manage.py

export APP_UID := $(shell id -u)
export APP_GID := $(shell id -g)

help: ## Show this list
	@grep -hE '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | sort | awk -F ':.*## ' '{printf "  %-12s %s\n", $$1, $$2}'

up: ## Build and start everything
	$(COMPOSE) up -d --build --wait

down: ## Stop everything
	$(COMPOSE) down

logs: ## Follow the logs
	$(COMPOSE) logs -f web worker

shell: ## Open a Django shell
	$(MANAGE) shell

seed: ## Add sample data
	$(MANAGE) seed

superuser: ## Create an administrator
	$(MANAGE) createsuperuser

migration: ## Create migrations: make migration
	$(MANAGE) makemigrations

migrate: ## Apply migrations
	$(MANAGE) migrate

test: ## Run the tests with coverage
	$(RUN) pytest --cov

lint: ## Check style
	$(RUN) sh -c "ruff check . && ruff format --check ."

format: ## Fix style
	$(RUN) sh -c "ruff check --fix . && ruff format ."

.PHONY: help up down logs shell seed superuser migration migrate test lint format
