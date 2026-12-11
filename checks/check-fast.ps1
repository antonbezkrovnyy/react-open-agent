$ErrorActionPreference = 'Stop'
$env:UV_PROJECT_ENVIRONMENT = (Resolve-Path (Join-Path $PSScriptRoot '..\src\.venv')).Path

uv run ruff check src
uv run pyright
uv run lint-imports
uv run pytest -q -m "not db"
