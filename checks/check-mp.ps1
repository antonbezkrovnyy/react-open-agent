$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$failed = @()

# Static/runtime MP tests run separately from common+Native and reference suites.
# Official Linux rcc/normalizer-cli acceptance is not claimed by this gate.
if (-not $env:PARSER_DATABASE_URL) {
    $env:PARSER_DATABASE_URL = 'postgresql+psycopg://parser:parser-local-only@127.0.0.1:55433/parser_test'
}
if (-not $env:NORMALIZATION_DATABASE_URL) {
    $env:NORMALIZATION_DATABASE_URL = $env:PARSER_DATABASE_URL
}
if (-not $env:TAXONOMY_DATABASE_URL) {
    $env:TAXONOMY_DATABASE_URL = $env:PARSER_DATABASE_URL
}
$env:PARSER_TARGET_MODE = 'mp'
$env:NORMALIZATION_MODE = 'mp'
$env:TAXONOMY_MODE = 'mp'
$env:TAXONOMY_TARGET_MODE = 'mp'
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

# MP gate independence: MP suites must not reference native corpora at all.
Push-Location (Join-Path $root 'src/parser_agent')
try {
    uv run python ../../checks/check-mp-no-native-corpus.py
    if ($LASTEXITCODE -ne 0) {
        $script:failed += 'check-mp-no-native-corpus'
    }
} finally {
    Pop-Location
}

Invoke-Step 'parser_agent' 'mp and not acceptance and not native and not cross_agent'
Invoke-Step 'normalization_agent' 'mp and not native and not cross_agent'
Invoke-Step 'taxonomy_agent' 'mp and not infra and not native and not reference_mp_siem_8_0 and not reference_mp_siem_28_0 and not cross_agent'

if ($failed.Count -gt 0) {
    Write-Host "MP checks failed: $($failed -join ', ')"
    exit 1
}
