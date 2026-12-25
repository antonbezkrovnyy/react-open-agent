$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$failed = @()

# Native-specific tests run separately from common, MP, reference and cross-agent suites.
if (-not $env:PARSER_DATABASE_URL) {
    $env:PARSER_DATABASE_URL = 'postgresql+psycopg://parser:parser-local-only@127.0.0.1:55433/parser_test'
}
if (-not $env:NORMALIZATION_DATABASE_URL) {
    $env:NORMALIZATION_DATABASE_URL = $env:PARSER_DATABASE_URL
}
if (-not $env:TAXONOMY_DATABASE_URL) {
    $env:TAXONOMY_DATABASE_URL = $env:PARSER_DATABASE_URL
}
$env:PARSER_TARGET_MODE = 'native'
$env:NORMALIZATION_MODE = 'native'
$env:TAXONOMY_MODE = 'factory'
$env:TAXONOMY_TARGET_MODE = 'native'
$env:PARSER_SEMANTIC_MODE = 'lexical'

function Invoke-Step([string]$project, [string]$filter) {
    Push-Location (Join-Path $root "src/$project")
    try {
        uv run pytest -q -m $filter
        if ($LASTEXITCODE -ne 0) {
            $script:failed += "$project`: pytest -m $filter"
        }
    } finally {
        Pop-Location
    }
}

Invoke-Step 'parser_agent' 'native and not acceptance and not cross_agent'
Invoke-Step 'normalization_agent' 'native and not cross_agent'
Invoke-Step 'taxonomy_agent' 'native and not infra and not cross_agent'

if ($failed.Count -gt 0) {
    Write-Host "Native checks failed: $($failed -join ', ')"
    exit 1
}
