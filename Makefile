.PHONY: check test lint types fmt

check: lint types test

lint:
	uv run ruff check src tests

types:
	uv run mypy src

test:
	uv run pytest

fmt:
	uv run ruff format src tests
	uv run ruff check --fix src tests
