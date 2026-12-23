$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$failed = @()

# Текущий gate — agent/parser + Logicore export. Web и Rust намеренно исключены по решению
# владельца 2026-12-21; при будущих изменениях тех пакетов нужен отдельный целевой gate.

# Каждая команда шага проверяется отдельно: раньше проверялся только
# $LASTEXITCODE последней команды блока, и падение ruff/pyright/per-commit
# линтеров затиралось зелёным pytest.
function Invoke-Step([string]$project, [string[]]$commands) {
    Push-Location (Join-Path $root "src/$project")
    try {
        foreach ($command in $commands) {
            Invoke-Expression $command
            if ($LASTEXITCODE -ne 0) {
                Write-Host "[$project] failed: $command"
                $script:failed += "$project`: $command"
            }
        }
    } finally {
        Pop-Location
    }
}

Invoke-Step 'agent_core' @(
    'uv run ruff check src',
    'uv run pytest -q'
)

Invoke-Step 'parser_agent' @(
    'uv run ruff check src',
    'uv run pyright',
    'uv run lint-imports',
    'uv run python scripts/check_domain_docs.py',
    'uv run python scripts/check_error_codes.py',
    'uv run pytest -q -m "not db and not acceptance" -n 2'
)

Invoke-Step 'normalization_agent' @(
    'uv run ruff check src',
    'uv run pyright',
    'uv run lint-imports',
    'uv run python scripts/check_domain_docs.py',
    'uv run python scripts/check_error_codes.py',
    'uv run pytest -q -m "not db" -n 2'
)

Invoke-Step 'taxonomy_agent' @(
    'uv run ruff check src',
    'uv run pyright',
    'uv run lint-imports',
    'uv run python scripts/check_domain_docs.py',
    'uv run python scripts/check_error_codes.py',
    'uv run pytest -q -m "not db and not infra"'
)

Invoke-Step 'rule_orchestration' @(
    'uv run ruff check src',
    'uv run pyright',
    'uv run lint-imports',
    'uv run python scripts/check_domain_docs.py',
    'uv run python scripts/check_error_codes.py',
    'uv run pytest -q'
)

Invoke-Step 'coordinated_workflow' @(
    'uv run ruff check src',
    'uv run pyright',
    'uv run lint-imports',
    'uv run pytest -q'
)

Invoke-Step 'runtime_gateway' @(
    'uv run ruff check src',
    'uv run pyright',
    'uv run pytest -q'
)

Invoke-Step 'mp_siem_sdk' @(
    'uv run ruff check src',
    'uv run pyright',
    'uv run pytest -q'
)

Invoke-Step 'mpsiem_xp_converter' @(
    'uv run ruff check src',
    'uv run pytest -q -m "not infra"'
)

Invoke-Step 'logicore_export' @(
    'uv run ruff check src',
    'uv run pyright',
    'uv run lint-imports',
    'uv run pytest -q'
)

if ($failed.Count -gt 0) {
    Write-Host "Checks failed: $($failed -join ', ')"
    exit 1
}
