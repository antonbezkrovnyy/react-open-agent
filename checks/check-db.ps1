$ErrorActionPreference = 'Stop'
$env:UV_PROJECT_ENVIRONMENT = (Resolve-Path (Join-Path $PSScriptRoot '..\src\.venv')).Path

if (-not $env:PARSER_DATABASE_URL) {
    $env:PARSER_DATABASE_URL = 'postgresql+psycopg://parser:parser-local-only@127.0.0.1:55432/parser_test'
}
$env:PARSER_SEMANTIC_MODE = 'lexical'

uv run alembic -c src/parser_registry/alembic.ini upgrade head
uv run pytest -q -m db
