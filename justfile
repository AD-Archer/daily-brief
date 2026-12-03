# Development commands. `just` lists them.

port := "8080"

default:
    @just --list

# Backend on :8080 plus the Vite UI with hot reload on :5173 (open http://localhost:5173/settings/)
dev: _deps
    #!/usr/bin/env bash
    set -euo pipefail
    trap 'kill 0' EXIT INT TERM
    uv run daily-brief serve --port {{port}} &
    (cd web && npm run dev) &
    wait

# Build the UI, then serve the paper and settings like production (http://localhost:8080/settings/)
run: _deps
    cd web && npm run build
    uv run daily-brief serve --port {{port}}

# Run the tests
test:
    uv run pytest -q

_deps:
    uv sync --quiet
    [ -d web/node_modules ] || (cd web && npm install)
