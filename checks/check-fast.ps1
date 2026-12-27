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
    'uv run pytest -q',
    'uv run python ../../checks/check-tool-schema-visibility.py'
)

Invoke-Step 'parser_agent' @(
    'uv run ruff check src',
    'uv run pyright',
    'uv run lint-imports',
    'uv run python ../../checks/check-mode-boundaries.py parser_agent',
    'uv run python scripts/check_domain_docs.py',
    'uv run python scripts/check_error_codes.py',
    'uv run pytest -q -m "not db and not acceptance and not native and not mp and not cross_agent" -n 2'
)

Invoke-Step 'normalization_agent' @(
    'uv run ruff check src',
    'uv run pyright',
    'uv run lint-imports',
    'uv run python ../../checks/check-mode-boundaries.py normalization_agent',
    'uv run python scripts/check_domain_docs.py',
    'uv run python scripts/check_error_codes.py',
    'uv run pytest -q -m "not db and not native and not mp and not cross_agent" -n 2'
)

Invoke-Step 'taxonomy_agent' @(
    'uv run ruff check src',
    'uv run pyright',
    'uv run lint-imports',
    'uv run python ../../checks/check-mode-boundaries.py taxonomy_agent',
    'uv run python scripts/check_domain_docs.py',
    'uv run python scripts/check_error_codes.py',
    'uv run pytest -q -m "not db and not infra and not native and not mp and not reference_mp_siem_8_0 and not reference_mp_siem_28_0 and not cross_agent"'
)

# runtime_gateway is entirely cross-agent and runs only in check-cross-agent.ps1.

Invoke-Step 'pipeline_runner' @(
    'uv run ruff check src tests',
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
