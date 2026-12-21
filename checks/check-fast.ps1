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
    'uv run pytest -q -m "not db"'
)

Invoke-Step 'normalization_agent' @(
    'uv run ruff check src',
    'uv run pyright',
    'uv run lint-imports',
    'uv run python scripts/check_domain_docs.py',
    'uv run python scripts/check_error_codes.py',
    'uv run pytest -q -m "not db"'
)

Invoke-Step 'taxonomy_agent' @(
    'uv run ruff check src',
    'uv run pyright',
    'uv run lint-imports',
    'uv run python scripts/check_domain_docs.py',
    'uv run python scripts/check_error_codes.py',
    'uv run pytest -q -m "not db"'
)

Invoke-Step 'rule_orchestration' @(
    'uv run ruff check src',
    'uv run pyright',
    'uv run lint-imports',
    'uv run python scripts/check_domain_docs.py',
    'uv run python scripts/check_error_codes.py',
    'uv run pytest -q'
)

Invoke-Step 'mp_siem_sdk' @(
    'uv run ruff check src',
    'uv run pyright',
    'uv run pytest -q'
)

Invoke-Step 'web' @(
    'uv run ruff check src',
    'uv run pytest -q',
    'npm --prefix frontend test',
    'npm --prefix frontend run build'
)

if (Get-Command cargo -ErrorAction SilentlyContinue) {
    Invoke-Step 'rust_log_data_plane' @(
        'cargo fmt --check',
        'cargo test',
        'cargo clippy --all-targets -- -D warnings'
    )
} elseif (Get-Command docker -ErrorAction SilentlyContinue) {
    Invoke-Step 'rust_log_data_plane' @(
        'docker run --rm -v "${PWD}:/work" -w /work rust:1.85-bookworm cargo test'
    )
} else {
    Write-Host '[rust_log_data_plane] SKIP: neither cargo nor Docker toolchain is available'
}

if ($failed.Count -gt 0) {
    Write-Host "Checks failed: $($failed -join ', ')"
    exit 1
}
