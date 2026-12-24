#!/usr/bin/env bash
# 検査を全部動かす。1つでも落ちたら、そこで止まる
set -euo pipefail
cd "$(dirname "$0")"
uv run --locked ruff format --check .
uv run --locked ruff check .
uv run --locked mypy
uv run --locked pytest -q --tb=short
uv run --locked python -m seiji_shikin.guard
