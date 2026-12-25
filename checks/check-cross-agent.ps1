$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$failed = @()

# Cross-agent contracts run separately with explicit mode/reference and isolated resources.
if (-not $env:PARSER_DATABASE_URL) {
    $env:PARSER_DATABASE_URL = 'postgresql+psycopg://parser:parser-local-only@127.0.0.1:55433/parser_test'
}
if (-not $env:NORMALIZATION_DATABASE_URL) {
    $env:NORMALIZATION_DATABASE_URL = $env:PARSER_DATABASE_URL
}
if (-not $env:TAXONOMY_DATABASE_URL) {
    $env:TAXONOMY_DATABASE_URL = $env:PARSER_DATABASE_URL
}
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

$env:PARSER_TARGET_MODE = 'native'
$env:NORMALIZATION_MODE = 'native'
$env:TAXONOMY_MODE = 'factory'
$env:TAXONOMY_TARGET_MODE = 'native'
Invoke-Step 'normalization_agent' 'cross_agent and native'
Invoke-Step 'taxonomy_agent' 'cross_agent and native and not infra'
Invoke-Step 'runtime_gateway' 'cross_agent'

$env:PARSER_TARGET_MODE = 'mp'
$env:NORMALIZATION_MODE = 'mp'
$env:TAXONOMY_MODE = 'mp'
$env:TAXONOMY_TARGET_MODE = 'mp'
$env:TAXONOMY_REFERENCE = 'mp_siem_8.0'
Invoke-Step 'taxonomy_agent' 'cross_agent and mp and reference_mp_siem_8_0 and not infra'

if ($failed.Count -gt 0) {
    Write-Host "Cross-agent checks failed: $($failed -join ', ')"
    exit 1
}
