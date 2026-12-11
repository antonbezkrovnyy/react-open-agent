$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$failed = @()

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
    uv run ruff check src
    uv run pyright
    uv run lint-imports
    uv run pytest -q -m "not db"
}

Invoke-Step 'normalization_registry' {
    uv run ruff check src
    uv run pytest -q -m "not db"
}

Invoke-Step 'web' {
    uv run ruff check src
    uv run pytest -q
}

if ($failed.Count -gt 0) {
    Write-Error "Checks failed: $($failed -join ', ')"
    exit 1
}
