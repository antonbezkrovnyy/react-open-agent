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

Invoke-Step 'parser_registry' {
    uv run alembic -c alembic.ini upgrade head
    uv run pytest -q -m db
}

Invoke-Step 'normalization_registry' {
    uv run pytest -q -m db
}

if ($failed.Count -gt 0) {
    Write-Error "Database checks failed: $($failed -join ', ')"
    exit 1
}
