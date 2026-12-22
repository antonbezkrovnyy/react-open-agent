$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent

# Full-corpus acceptance is deliberately opt-in and never runs inside fast/db gates.
if (-not $env:PARSER_DATABASE_URL) {
    $env:PARSER_DATABASE_URL = 'postgresql+psycopg://parser:parser-local-only@127.0.0.1:55433/parser_test'
}
$env:PARSER_TARGET_MODE = 'native'
$env:PARSER_SEMANTIC_MODE = 'lexical'

Push-Location (Join-Path $root 'src/parser_agent')
try {
    uv run pytest -q -m acceptance -n 2
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
