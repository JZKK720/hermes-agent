<#
.SYNOPSIS
    docker/deploy.ps1 — One-liner installer for the JZKK720/hermes-agent fork (Windows)

.DESCRIPTION
    Windows PowerShell mirror of docker/deploy.sh. Installs the Hermes stack
    on a fresh Windows machine using the fork's published GHCR image.

.USAGE
    Fresh machine (piped from GitHub):
        irm https://raw.githubusercontent.com/JZKK720/hermes-agent/main/docker/deploy.ps1 | iex

    Or clone first, then run:
        powershell -ExecutionPolicy Bypass -File docker/deploy.ps1

.PREREQUISITES
    - Docker Desktop (with Compose v2): https://docs.docker.com/desktop/setup/windows-install/
    - Ollama running on host port 11434 with a model pulled:
        ollama pull nemotron-3.5-lightning:30b-a3b

.WHAT IT DOES
    1. Clones JZKK720/hermes-agent (skipped if already cloned)
    2. Generates and validates required local credentials
    3. Migrates persisted deployment security state with the pinned image
    4. Recreates the stack from the fork's GHCR-published image with:
       docker compose -f docker-compose.upstream.yml up -d --pull always --force-recreate --remove-orphans
#>

#Requires -Version 5.1

$ErrorActionPreference = 'Stop'

$RepoUrl = 'https://github.com/JZKK720/hermes-agent.git'
$RepoDir = 'hermes-agent'
$ComposeFile = 'docker-compose.upstream.yml'
$RequiredCredentialKeys = @(
    'API_SERVER_KEY',
    'HERMES_DASHBOARD_BASIC_AUTH_USERNAME',
    'HERMES_DASHBOARD_BASIC_AUTH_PASSWORD',
    'HERMES_DASHBOARD_BASIC_AUTH_SECRET'
)
$KnownPublicCredentialValues = @(
    'admin'
    'hermes'
    '3f0d6858ecbec71417f5907d78d2f6c2618e7f57d89c4ebc6e6a71efeb5bc5cb'
    '28765d337208aa3c0b6671cb1969e8cad9c22d7b7967b216'
    '28765d337208aa3c0b6671cb1969e8cad9c22d7b7967b21628765d337208aa3c'
    'scrypt$16384$8$1$QJMs7wfRIelUP6tXKnzgTg==$d4nrKch8xCpKe5pV5hGK5S+CnJrLLF8idO56e58Tlhw='
)

# ── Helpers ───────────────────────────────────────────────────────────────────
function Write-Log  { param([string]$Msg) Write-Host       "[hermes] $Msg" -ForegroundColor Cyan }
function Write-Ok   { param([string]$Msg) Write-Host       "[hermes] $Msg" -ForegroundColor Green }
function Write-Warn2 { param([string]$Msg) Write-Host      "[hermes] $Msg" -ForegroundColor Yellow }
function Write-Die  { param([string]$Msg) Write-Host "[hermes] ERROR: $Msg" -ForegroundColor Red; throw $Msg }

# Treat non-zero exit codes from native commands as errors (PS7+ does this
# automatically when $PSNativeCommandUseErrorActionPreference is true; for
# PS5.1 we check $LASTEXITCODE explicitly after each native call).
function Invoke-Native {
    param([scriptblock]$Block, [string]$Description = 'command')
    & $Block
    if ($LASTEXITCODE -ne 0) {
        Write-Die "$Description exited with code $LASTEXITCODE"
    }
}

function Get-CurrentPowerShellExecutable {
    $path = (Get-Process -Id $PID -ErrorAction SilentlyContinue).Path
    if ($path) {
        return $path
    }
    foreach ($candidate in @(
        (Join-Path $PSHOME 'pwsh.exe'),
        (Join-Path $PSHOME 'powershell.exe')
    )) {
        if (Test-Path -LiteralPath $candidate -PathType Leaf) {
            return $candidate
        }
    }
    Write-Die 'Could not locate the current PowerShell executable.'
}

function Get-EnvAssignment {
    param([string]$Line)

    if ($Line -match '^\s*(?:export\s+)?([^\s=]+)\s*=(.*)$') {
        return [pscustomobject]@{
            Name = $Matches[1].TrimEnd()
            Value = $Matches[2]
        }
    }
    return $null
}

function Assert-RequiredCredentials {
    param([string]$Path)

    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        Write-Die 'Required credential file data/.env is missing.'
    }
    $lines = [System.IO.File]::ReadAllLines($Path)
    foreach ($key in $RequiredCredentialKeys) {
        $values = @(
            foreach ($line in $lines) {
                $assignment = Get-EnvAssignment -Line $line
                if ($assignment -and $assignment.Name -eq $key) {
                    $value = $assignment.Value.Trim()
                    if ($value.Length -ge 2 -and
                        (($value[0] -eq '"' -and $value[$value.Length - 1] -eq '"') -or
                         ($value[0] -eq "'" -and $value[$value.Length - 1] -eq "'"))) {
                        $value = $value.Substring(1, $value.Length - 2)
                    }
                    $value
                }
            }
        )
        if ($values.Count -ne 1 -or
            [string]::IsNullOrWhiteSpace($values[0]) -or
            $KnownPublicCredentialValues -contains $values[0]) {
            Write-Die "Required credential $key is missing, duplicated, or unsafe in data/.env"
        }
    }
}

# ── Preflight checks ──────────────────────────────────────────────────────────
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    Write-Die "docker not found. Install Docker Desktop: https://docs.docker.com/desktop/setup/windows-install/"
}
try {
    $composeVersion = docker compose version 2>&1
    if ($LASTEXITCODE -ne 0) {
        Write-Die "docker compose (v2) not found. Upgrade Docker Desktop or install the Compose plugin."
    }
} catch {
    Write-Die "docker compose (v2) not found. Upgrade Docker Desktop or install the Compose plugin."
}

# ── Confirm Ollama is reachable ───────────────────────────────────────────────
$ollamaOk = $false
try {
    $null = Invoke-WebRequest -Uri 'http://localhost:11434/api/tags' -UseBasicParsing -TimeoutSec 3 -ErrorAction Stop
    $ollamaOk = $true
} catch {
    $ollamaOk = $false
}
if ($ollamaOk) {
    Write-Ok "Ollama is running on :11434"
} else {
    Write-Warn2 "Ollama not detected on :11434 — containers will start but model calls will fail."
    Write-Warn2 "Start Ollama and run: ollama pull nemotron-3.5-lightning:30b-a3b"
}

# ── Clone (if not already inside the repo) ────────────────────────────────────
if (-not (Test-Path 'docker-compose.yml')) {
    Write-Log "Cloning $RepoUrl ..."
    Invoke-Native { git clone $RepoUrl $RepoDir }
    Set-Location $RepoDir
} else {
    Write-Log "Already inside hermes-agent repo — skipping clone."
}

# ── Generate and validate required local credentials ───────────────────────────
$repoRoot = (Get-Location).Path
$dataDir = Join-Path $repoRoot 'data'
$envPath = Join-Path $dataDir '.env'
$secretsGeneratorPath = Join-Path $repoRoot 'docker\generate-secrets.ps1'
$migrationScriptPath = Join-Path $repoRoot 'docker\migrate-deployment-security.py'
if (-not (Test-Path -LiteralPath $secretsGeneratorPath -PathType Leaf)) {
    Write-Die 'Required native credential generator docker/generate-secrets.ps1 is missing.'
}
if (-not (Test-Path -LiteralPath $migrationScriptPath -PathType Leaf)) {
    Write-Die 'Required persisted-state migration docker/migrate-deployment-security.py is missing.'
}

Write-Log 'Generating required deployment credentials ...'
$powerShellExecutable = Get-CurrentPowerShellExecutable
Invoke-Native {
    & $powerShellExecutable -NoProfile -NonInteractive -ExecutionPolicy Bypass `
        -File $secretsGeneratorPath
} -Description 'credential generation'
Assert-RequiredCredentials -Path $envPath

# ── Migrate persisted deployment security state ──────────────────────────────
Write-Log 'Validating and migrating persisted deployment security state ...'
$migrationScript = (Resolve-Path -LiteralPath $migrationScriptPath).Path
$migrationVolume = "${migrationScript}:/opt/migrate-deployment-security.py:ro"
$hadForkImageOverride = Test-Path Env:HERMES_FORK_IMAGE
$forkImageOverride = $env:HERMES_FORK_IMAGE
$env:HERMES_FORK_IMAGE = ''
try {
    Invoke-Native {
        docker compose -f $ComposeFile run --rm --no-deps --no-TTY `
            --entrypoint= --volume $migrationVolume hermes-gateway `
            python3 /opt/migrate-deployment-security.py --data-dir /opt/data
    } -Description 'persisted security migration'
} finally {
    if ($hadForkImageOverride) {
        $env:HERMES_FORK_IMAGE = $forkImageOverride
    } else {
        Remove-Item Env:HERMES_FORK_IMAGE -ErrorAction SilentlyContinue
    }
}

# ── Pull + recreate ───────────────────────────────────────────────────────────
Write-Log "Refreshing the fork's GHCR-published Hermes image and recreating services..."
Invoke-Native { docker compose -f $ComposeFile up -d --pull always --force-recreate --remove-orphans }

# ── Done ──────────────────────────────────────────────────────────────────────
Write-Host ''
Write-Ok  'Hermes-Agent is up!'
Write-Host ''
Write-Host '  Web UI              : http://localhost:9119' -ForegroundColor Cyan
Write-Host '  WeChat gateway      : hermes-gateway (outbound only, no host port)' -ForegroundColor Cyan
Write-Host '  PostgreSQL          : localhost:5433' -ForegroundColor Cyan
Write-Host ''
Write-Host '  Interactive CLI     : docker exec -it hermes-web hermes' -ForegroundColor Cyan
Write-Host '  Connect WeChat      : open http://localhost:9119 -> Channels -> Set up with QR' -ForegroundColor Cyan
Write-Host '  View logs           : docker compose -f docker-compose.upstream.yml logs -f' -ForegroundColor Cyan
Write-Host '  Stop all            : docker compose -f docker-compose.upstream.yml down' -ForegroundColor Cyan
Write-Host ''
Write-Warn2 'Config lives in data/config.yaml — edit the model name or settings there.'
Write-Warn2 'Default model: nemotron-3.5-lightning:30b-a3b — change it in data/config.yaml'
Write-Warn2 'Vision model: qwen3.8:27b (for image analysis) — pull it with: ollama pull qwen3.8:27b'
Write-Warn2 'Ollama is reached at http://host.docker.internal:11434 — make sure it is running on the host.'