$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$failed = @()

if (-not $env:PARSER_DATABASE_URL) {
    $env:PARSER_DATABASE_URL = 'postgresql+psycopg://parser:parser-local-only@127.0.0.1:55432/parser_test'
}
$env:PARSER_SEMANTIC_MODE = 'lexical'

function Invoke-Step([string]$project, [scriptblock]$block) {
    Push-Location (Join-Path $root "src/$project")
    try {
        & $block
        if ($LASTEXITCODE -ne 0) { $script:failed += $project }
    } finally {
        Pop-Location
    }
}

Invoke-Step 'parser_agent' {
    uv run alembic -c alembic.ini upgrade head
    # xdist: каждый воркер получает parser_test_gwN (conftest), tests не толкаются за schema-drop.
    # -n 2: на 16-ГБ/8-ядерной машине этой экосистемы 4 одновременных Postgres-воркера уже душат хост.
    uv run pytest -q -m db -n 2
}

Invoke-Step 'normalization_agent' {
    uv run pytest -q -m db
}

if ($failed.Count -gt 0) {
    Write-Error "Database checks failed: $($failed -join ', ')"
    exit 1
}
