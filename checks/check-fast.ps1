$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$failed = @()

# Каждая команда шага проверяется отдельно: раньше проверялся только
# $LASTEXITCODE последней команды блока, и падение ruff/pyright/per-commit
# линтеров затиралось зелёным pytest.
function Invoke-Step([string]$project, [string[]]$commands) {
    Push-Location (Join-Path $root "src/$project")
    try {
        foreach ($command in $commands) {
            Invoke-Expression $command
            if ($LASTEXITCODE -ne 0) {
                Write-Error "[$project] failed: $command"
                $script:failed += $project
            }
        }
    } finally {
        Pop-Location
    }
}

Invoke-Step 'parser_agent' @(
    'uv run ruff check src',
    'uv run pyright',
    'uv run lint-imports',
    'uv run pytest -q -m "not db"'
)

Invoke-Step 'normalization_agent' @(
    'uv run ruff check src',
    'uv run pyright',
    'uv run lint-imports',
    'uv run pytest -q -m "not db"'
)

Invoke-Step 'taxonomy_agent' @(
    'uv run ruff check src',
    'uv run pyright',
    'uv run lint-imports',
    'uv run pytest -q -m "not db"'
)

Invoke-Step 'rule_orchestration' @(
    'uv run ruff check src',
    'uv run pyright',
    'uv run lint-imports',
    'uv run pytest -q'
)

Invoke-Step 'mp_siem_sdk' @(
    'uv run ruff check src',
    'uv run pyright',
    'uv run pytest -q'
)

Invoke-Step 'web' @(
    'uv run ruff check src',
    'uv run pytest -q'
)

if ($failed.Count -gt 0) {
    Write-Error "Checks failed: $($failed -join ', ')"
    exit 1
}
