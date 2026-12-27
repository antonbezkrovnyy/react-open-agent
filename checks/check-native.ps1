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

# Native independence: native composition roots must not load mp_siem_sdk at all
# (blocked-import subprocess test per agent; see tests/test_native_sdk_independence.py).
function Invoke-IndependenceStep([string]$project) {
    Push-Location (Join-Path $root "src/$project")
    try {
        uv run pytest -q tests/test_native_sdk_independence.py
        if ($LASTEXITCODE -ne 0) {
            $script:failed += "$project`: native sdk independence"
        }
    } finally {
        Pop-Location
    }
}

Invoke-IndependenceStep 'parser_agent'
Invoke-IndependenceStep 'normalization_agent'
Invoke-IndependenceStep 'taxonomy_agent'

Invoke-Step 'parser_agent' 'native and not acceptance and not cross_agent'
Invoke-Step 'normalization_agent' 'native and not cross_agent'
Invoke-Step 'taxonomy_agent' 'native and not infra and not cross_agent'

if ($failed.Count -gt 0) {
    Write-Host "Native checks failed: $($failed -join ', ')"
    exit 1
}
