$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$failed = @()

# Reference suites run in separate Python processes with explicit reference env.
# They exercise static/runtime mapping only and never claim official MP SDK acceptance.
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
$env:TAXONOMY_MODE = 'mp'
$env:TAXONOMY_TARGET_MODE = 'mp'

function Invoke-Reference([string]$reference, [string]$marker) {
    $env:TAXONOMY_REFERENCE = $reference
    Push-Location (Join-Path $root 'src/taxonomy_agent')
    try {
        uv run pytest -q -m "$marker and not infra and not cross_agent"
        if ($LASTEXITCODE -ne 0) {
            $script:failed += "$reference`: pytest -m $marker"
        }
    } finally {
        Pop-Location
    }
}

Invoke-Reference 'mp_siem_8.0' 'reference_mp_siem_8_0'
Invoke-Reference 'mp_siem_28.0' 'reference_mp_siem_28_0'

if ($failed.Count -gt 0) {
    Write-Host "Reference checks failed: $($failed -join ', ')"
    exit 1
}
