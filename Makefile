# `make -j check` runs the independent parts at the same time.
MAKEFLAGS += --output-sync=target

PYTHON ?= python3
PY := .venv/bin/python
UV := $(shell command -v uv 2>/dev/null)
INSTALL = $(if $(UV),$(UV) pip install --python $(PY),$(PY) -m pip install)
PYTEST_WORKERS ?= auto

# The MCP service has its own packages, and so its own environment. The recipes run in mcp/.
MCP_PY := .venv/bin/python
MCP_INSTALL = $(if $(UV),$(UV) pip install --python $(MCP_PY),$(MCP_PY) -m pip install)

.PHONY: check check-py check-web ruff mypy pytest private eslint tsc vitest web-build \
	check-mcp ruff-mcp mypy-mcp pytest-mcp shared-mcp \
	smoke setup setup-py setup-web setup-smoke setup-mcp format lock run dev-web

check: check-py check-web

check-py: ruff mypy pytest private

check-web: eslint tsc vitest web-build

# Not part of `check`: it needs `make setup-mcp`, and shared-mcp reads from GitHub.
check-mcp: ruff-mcp mypy-mcp pytest-mcp shared-mcp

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

ruff-mcp:
	cd mcp && $(MCP_PY) -m ruff check .
	cd mcp && $(MCP_PY) -m ruff format --check .

mypy-mcp:
	cd mcp && $(MCP_PY) -m mypy

pytest-mcp:
	cd mcp && $(MCP_PY) -m pytest -q -n $(PYTEST_WORKERS)

# The files that mcp/shared.lock covers are still those of the pinned commit. It exits with 1 when
# one differs, which fails at once, and with 2 when it could not tell. GitHub sometimes answers that
# it is busy, so that is tried again, up to three times.
shared-mcp:
	@cd mcp && for wait in 5 15 30 0; do \
		status=0; $(MCP_PY) scripts/sync_shared.py --check || status=$$?; \
		if [ $$status -ne 2 ] || [ $$wait -eq 0 ]; then exit $$status; fi; \
		echo "Not checked. Trying again in $$wait seconds."; sleep $$wait; \
	done

# The whole app in Chromium and WebKit. Not part of `check`, which needs no browser.
# `make smoke SMOKE_ARGS="--project='chromium*'"` runs only some of it.
smoke: web-build
	cd web && npx --no-install playwright test -c e2e/playwright.config.ts $(SMOKE_ARGS)

setup: setup-py setup-web

setup-py:
	test -x $(PY) || $(if $(UV),$(UV) venv --python $(PYTHON) .venv,$(PYTHON) -m venv .venv)
	$(INSTALL) -c requirements.lock -e '.[dev]'

setup-web:
	cd web && npm ci

# Playwright's own browsers. With SMOKE_DEPS=--with-deps, on Debian and Ubuntu only, also the
# system packages they need, through sudo.
setup-smoke:
	cd web && npx --no-install playwright install $(SMOKE_DEPS) --only-shell chromium webkit

setup-mcp:
	cd mcp && { test -x $(MCP_PY) || $(if $(UV),$(UV) venv --python $(PYTHON) .venv,$(PYTHON) -m venv .venv); }
	cd mcp && $(MCP_INSTALL) -c requirements.lock -e '.[dev]'

format:
	$(PY) -m ruff check --fix .
	$(PY) -m ruff format .

lock:
	uv pip compile pyproject.toml --universal --python-version 3.12 -o requirements.lock
	cd mcp && uv pip compile pyproject.toml --universal --python-version 3.12 -o requirements.lock

run:
	FIG_MUSIC_DIR=$${FIG_MUSIC_DIR:-music} FIG_DATA_DIR=$${FIG_DATA_DIR:-data} \
		$(PY) -m uvicorn --factory fig.app:create_app_from_env --reload --port 8080

dev-web:
	cd web && npm run dev
