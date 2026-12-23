.PHONY: help check status

COMPOSE_FILE := infrastructure/docker-compose.yml

help: ## Show available repository commands
	@grep -E '^[a-zA-Z0-9_-]+:.*?## ' $(MAKEFILE_LIST) | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "  %-12s %s\n", $$1, $$2}'

check: ## Run repository hygiene checks (secrets, links, JSON/YAML)
	python3 scripts/verify_repo.py

status: ## Show current branch, working tree status, and recent commits
	@echo "== Branch =="
	@git branch --show-current
	@echo "== Status =="
	@git status -s
	@echo "== Recent Commits =="
	@git log --oneline -n 5
