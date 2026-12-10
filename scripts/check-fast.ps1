$ErrorActionPreference = 'Stop'

uv run ruff check src
uv run pyright
uv run lint-imports
uv run pytest -q -m "not db"
