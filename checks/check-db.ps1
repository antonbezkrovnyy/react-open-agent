$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$failed = @()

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

# Каждая команда шага проверяется отдельно (см. check-fast.ps1): падение
# миграций не должно затираться зелёным pytest.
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

Invoke-Step 'parser_agent' @(
    'uv run alembic -c alembic.ini upgrade head',
    # xdist: каждый воркер получает parser_test_gwN (conftest), tests не толкаются за schema-drop.
    # -n 2: на 16-ГБ/8-ядерной машине этой экосистемы 4 одновременных Postgres-воркера уже душат хост.
    'uv run pytest -q -m "db and not acceptance and not native and not mp and not cross_agent" -n 2'
)

$env:NORMALIZATION_DATABASE_URL = $env:PARSER_DATABASE_URL
try {
    Invoke-Step 'normalization_agent' @(
        # CLI-путь миграций (alembic.ini, своя normalization_alembic_version) на тестовой БД:
        # pytest наводит схемы через storage.migrations, этот шаг проверяет конфиг CLI
        'uv run alembic -c alembic.ini upgrade head',
        'uv run pytest -q -m "db and not native and not mp and not cross_agent"'
    )
} finally {
    Remove-Item Env:NORMALIZATION_DATABASE_URL -ErrorAction SilentlyContinue
}

$env:TAXONOMY_DATABASE_URL = $env:PARSER_DATABASE_URL
try {
    Invoke-Step 'taxonomy_agent' @(
        'uv run alembic -c alembic.ini upgrade head',
        'uv run pytest -q -m "db and not infra and not native and not mp and not reference_mp_siem_8_0 and not reference_mp_siem_28_0 and not cross_agent"'
    )
} finally {
    Remove-Item Env:TAXONOMY_DATABASE_URL -ErrorAction SilentlyContinue
}

# runtime_gateway is entirely cross-agent and runs only in check-cross-agent.ps1.

if ($failed.Count -gt 0) {
    Write-Host "Database checks failed: $($failed -join ', ')"
    exit 1
}
