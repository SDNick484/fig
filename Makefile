# `make -j check` runs the independent parts at the same time.
MAKEFLAGS += --output-sync=target

PYTHON ?= python3
PY := .venv/bin/python
UV := $(shell command -v uv 2>/dev/null)
INSTALL = $(if $(UV),$(UV) pip install --python $(PY),$(PY) -m pip install)
PYTEST_WORKERS ?= auto

.PHONY: check check-py check-web ruff mypy pytest private eslint tsc vitest web-build \
	setup setup-py setup-web format lock run dev-web

check: check-py check-web

check-py: ruff mypy pytest private

check-web: eslint tsc vitest web-build

ruff:
	$(PY) -m ruff check .
	$(PY) -m ruff format --check .

mypy:
	$(PY) -m mypy

pytest:
	$(PY) -m pytest -q -n $(PYTEST_WORKERS)

private:
	$(PY) scripts/check_private.py

eslint:
	cd web && npm run -s lint

tsc:
	cd web && npm run -s typecheck

vitest:
	cd web && npm run -s test

web-build:
	cd web && npm run -s build

setup: setup-py setup-web

setup-py:
	test -x $(PY) || $(if $(UV),$(UV) venv --python $(PYTHON) .venv,$(PYTHON) -m venv .venv)
	$(INSTALL) -c requirements.lock -e '.[dev]'

setup-web:
	cd web && npm ci

format:
	$(PY) -m ruff check --fix .
	$(PY) -m ruff format .

lock:
	uv pip compile pyproject.toml --universal --python-version 3.12 -o requirements.lock

run:
	FIG_MUSIC_DIR=$${FIG_MUSIC_DIR:-music} FIG_DATA_DIR=$${FIG_DATA_DIR:-data} \
		$(PY) -m uvicorn --factory fig.app:create_app_from_env --reload --port 8080

dev-web:
	cd web && npm run dev
