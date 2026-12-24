.PHONY: help check status init-env compose-check up down ps logs etl-run tier-run pipeline-all

COMPOSE_FILE := docker-compose.yml
ENV_FLAG := $(if $(wildcard .env),--env-file .env,)

help: ## Show available repository commands
	@grep -E '^[a-zA-Z0-9_-]+:.*?## ' $(MAKEFILE_LIST) | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "  %-15s %s\n", $$1, $$2}'

check: ## Run repository hygiene checks (secrets, links, JSON/YAML)
	python3 scripts/verify_repo.py

status: ## Show current branch, working tree status, and recent commits
	@echo "== Branch =="
	@git branch --show-current
	@echo "== Status =="
	@git status -s
	@echo "== Recent Commits =="
	@git log --oneline -n 5

init-env: ## Create local .env from .env.example (if missing)
	@if [ ! -f .env ]; then \
		cp .env.example .env && echo "Created .env from .env.example (edit placeholders locally)."; \
	else \
		echo ".env already exists."; \
	fi

compose-check: ## Validate Docker Compose YAML syntax
	docker compose $(ENV_FLAG) -f $(COMPOSE_FILE) config --quiet

up: ## Start Docker Compose services in detached mode
	docker compose $(ENV_FLAG) -f $(COMPOSE_FILE) up -d

down: ## Stop and remove Docker Compose containers (keep named volumes)
	docker compose $(ENV_FLAG) -f $(COMPOSE_FILE) down

ps: ## List Docker Compose container status
	docker compose $(ENV_FLAG) -f $(COMPOSE_FILE) ps -a

logs: ## Show recent Docker Compose logs
	docker compose $(ENV_FLAG) -f $(COMPOSE_FILE) logs --tail=50

etl-run: ## Build and run the revenue Medallion ETL pipeline
	docker compose $(ENV_FLAG) -f $(COMPOSE_FILE) run --rm --build etl-runner

tier-run: ## Run 3-tier Hot/Warm/Cold lifecycle migration and benchmarks
	docker compose $(ENV_FLAG) -f $(COMPOSE_FILE) run --rm --build etl-runner python3 -m etl.run_tiering

pipeline-all: etl-run tier-run ## Run full Medallion ETL followed by 3-tier migration and benchmarks
