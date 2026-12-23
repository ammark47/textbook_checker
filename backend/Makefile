.DEFAULT_GOAL := help
UV := uv run
MANAGE := $(UV) python manage.py
# Engine tests run with the pytest-django plugin disabled, proving the engine needs no Django.
ENGINE_PYTEST := $(UV) pytest engine/tests -p no:django -o addopts="--disable-socket"

.PHONY: help install up down logs migrate makemigrations run worker recover test test-engine \
	test-engine-all test-app test-integration test-e2e lint format typecheck check evaluate \
	benchmark benchmark-stack walkthrough analyze quality-check cleanup-files schema superuser

help: ## Show available commands
	@$(UV) python -c "import re,pathlib;[print(f'{m[0]:<18} {m[1]}') for m in re.findall(r'^([a-z-]+):.*?## (.*)$$', pathlib.Path('Makefile').read_text(), re.M)]"

install: ## Install locked dependencies (including the pinned spaCy model)
	uv sync --locked

up: ## Start PostgreSQL, API and worker containers
	docker compose up -d --build

down: ## Stop containers
	docker compose down

logs: ## Follow container logs
	docker compose logs -f api worker

migrate: ## Apply database migrations
	$(MANAGE) migrate

makemigrations: ## Create new migrations
	$(MANAGE) makemigrations

run: ## Run the API on the host
	$(MANAGE) runserver 0.0.0.0:8000

worker: ## Run the database-backed task worker on the host
	$(MANAGE) recover_processing_jobs
	$(MANAGE) db_worker

recover: ## Recover interrupted or lost processing jobs
	$(MANAGE) recover_processing_jobs

superuser: ## Create an admin user
	$(MANAGE) createsuperuser

test: ## Run the complete test suite with coverage (requires the db container)
	$(UV) pytest --cov --cov-report=term-missing:skip-covered

test-engine: ## Fast engine tests (no Django, no database, no spaCy model)
	$(ENGINE_PYTEST) -m "not slow"

test-engine-all: ## All engine tests, including spaCy-backed ones
	$(ENGINE_PYTEST)

test-app: ## Django application tests
	$(UV) pytest apps

test-integration: ## Integration tests (PostgreSQL task backend, concurrency)
	$(UV) pytest tests/integration

test-e2e: ## End-to-end ingestion and analysis tests
	$(UV) pytest tests/end_to_end

lint: ## Lint and check formatting
	$(UV) ruff check .
	$(UV) ruff format --check .

format: ## Auto-format and fix lint issues
	$(UV) ruff format .
	$(UV) ruff check --fix .

typecheck: ## Static type checking
	$(UV) mypy .

check: lint typecheck test ## Lint, type check and test

evaluate: ## Evaluate diagnostic rules against labelled synthetic fixtures
	$(UV) python -m engine evaluate --output evaluation/reports/latest.json

quality-check: ## Fixture evaluate + sample diagnosis gates for coordinator loops
	$(UV) python -m engine quality-check --var-dir var --generate-benchmark --analyze-samples

benchmark: ## Engine-only runtime and memory: make benchmark FILE=path/to/book.pdf
	$(UV) python -m engine benchmark $(FILE)

walkthrough: ## HTML walkthrough of a book or report: make walkthrough FILE=path/to/book.pdf
	$(UV) python -m engine walkthrough $(FILE)

benchmark-stack: ## Full stack incl. PostgreSQL: make benchmark-stack FILE=book.pdf USER=name
	$(MANAGE) benchmark $(FILE) --user $(USER)

analyze: ## Analyze an ingested document inline: make analyze DOCUMENT=<uuid>
	$(MANAGE) analyze_document $(DOCUMENT) --now

cleanup-files: ## List stored files no document references (add ARGS=--delete to remove)
	$(MANAGE) cleanup_orphaned_files $(ARGS)

schema: ## Export the OpenAPI schema
	$(MANAGE) spectacular --file openapi.yaml --validate
