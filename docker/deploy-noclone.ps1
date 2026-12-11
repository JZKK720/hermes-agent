<#
.SYNOPSIS
    docker/deploy-noclone.ps1 — No-clone installer for the JZKK720/hermes-agent fork (Windows)

.DESCRIPTION
    Installs the Hermes stack on a fresh Windows machine WITHOUT cloning the
    full repository. Downloads the current Compose, config, env template, and
    native PowerShell credential generator, then pulls and recreates the stack
    from the fork's published GHCR image.

.USAGE
    Fresh machine (one command, no repo needed):
        irm https://raw.githubusercontent.com/JZKK720/hermes-agent/main/docker/deploy-noclone.ps1 | iex

    Or save and run locally:
        powershell -ExecutionPolicy Bypass -File docker/deploy-noclone.ps1

.PREREQUISITES
    - Docker Desktop (with Compose v2): https://docs.docker.com/desktop/setup/windows-install/
    - Ollama running on host port 11434 with a model pulled:
        ollama pull nemotron-3.5-lightning:30b-a3b

.WHAT IT DOES
    1. Creates a working directory (default: .\hermes-agent, override with -InstallDir)
    2. Downloads docker-compose.upstream.yml and the current deployment templates
    3. Generates and validates all required credentials in data/.env
    4. Migrates persisted security policy with the pinned Compose image
    5. Pulls and recreates the stack from the fork's GHCR-published image:
       docker compose -f docker-compose.upstream.yml up -d --pull always --force-recreate --remove-orphans

.PARAMETER InstallDir
    Directory to install into. Defaults to ".\hermes-agent" in the current location.

.PARAMETER Force
    Overwrite an existing install directory if it already has a compose file.

.EXAMPLE
    # Default install
    irm https://raw.githubusercontent.com/JZKK720/hermes-agent/main/docker/deploy-noclone.ps1 | iex

.EXAMPLE
    # Custom install directory
    irm https://raw.githubusercontent.com/JZKK720/hermes-agent/main/docker/deploy-noclone.ps1 | iex -InstallDir C:\hermes

.EXAMPLE
    # Run from a saved copy
    powershell -ExecutionPolicy Bypass -File docker/deploy-noclone.ps1 -InstallDir C:\hermes
#>

#Requires -Version 5.1
[CmdletBinding()]
param(
    [string]$InstallDir = '.\hermes-agent',
    [string]$RepoRawUrl = 'https://raw.githubusercontent.com/JZKK720/hermes-agent/main',
    [string]$ComposeFile = 'docker-compose.upstream.yml',
    [string]$ConfigFile = 'docker/hermes-config.yaml',
    [string]$EnvTemplateUrl = '',
    [string]$SecretsGeneratorUrl = '',
    [switch]$Force
)

$ErrorActionPreference = 'Stop'

$RepoRawUrl = $RepoRawUrl.TrimEnd('/')
if (-not $EnvTemplateUrl) { $EnvTemplateUrl = "$RepoRawUrl/docker/hermes-env.example" }
if (-not $SecretsGeneratorUrl) { $SecretsGeneratorUrl = "$RepoRawUrl/docker/generate-secrets.ps1" }
$RequiredCredentialKeys = @(
    'API_SERVER_KEY',
    'HERMES_DASHBOARD_BASIC_AUTH_USERNAME',
    'HERMES_DASHBOARD_BASIC_AUTH_PASSWORD',
    'HERMES_DASHBOARD_BASIC_AUTH_SECRET'
)

# ── Helpers ───────────────────────────────────────────────────────────────────
function Write-Log   { param([string]$Msg) Write-Host       "[hermes] $Msg" -ForegroundColor Cyan }
function Write-Ok    { param([string]$Msg) Write-Host       "[hermes] $Msg" -ForegroundColor Green }
function Write-Warn2 { param([string]$Msg) Write-Host       "[hermes] $Msg" -ForegroundColor Yellow }
function Write-Die   { param([string]$Msg) Write-Host "[hermes] ERROR: $Msg" -ForegroundColor Red; throw $Msg }

function Invoke-Native {
    param([scriptblock]$Block, [string]$Description = 'command')
    & $Block
    if ($LASTEXITCODE -ne 0) {
        Write-Die "$Description exited with code $LASTEXITCODE"
    }
}

function Save-FileFromUrl {
    param([string]$Url, [string]$OutPath)
    try {
        Invoke-WebRequest -Uri $Url -OutFile $OutPath -UseBasicParsing -TimeoutSec 30 -ErrorAction Stop
    } catch {
        Write-Die "Failed to download $Url : $($_.Exception.Message)"
    }
}

function Get-EnvValue {
    param(
        [string]$Path,
        [string]$Key
    )

    $value = ''
    foreach ($line in [System.IO.File]::ReadAllLines($Path)) {
        if ($line -match '^\s*(?:export\s+)?([^\s=]+)\s*=(.*)$' -and
            $Matches[1].TrimEnd() -ceq $Key) {
            $value = $Matches[2]
        }
    }
    return $value
}

function Assert-RequiredCredentials {
    param([string]$Path)

    foreach ($key in $RequiredCredentialKeys) {
        $value = Get-EnvValue -Path $Path -Key $key
        if ([string]::IsNullOrWhiteSpace($value) -or $value -eq '""' -or $value -eq "''") {
            Write-Die "Required credential $key is missing from data/.env"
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
    Write-Ok 'Ollama is running on :11434'
} else {
    Write-Warn2 'Ollama not detected on :11434 — containers will start but model calls will fail.'
    Write-Warn2 'Start Ollama and run: ollama pull nemotron-3.5-lightning:30b-a3b'
}

# ── Create install directory ──────────────────────────────────────────────────
$InstallDirFull = (Resolve-Path -Path '.' -ErrorAction SilentlyContinue).Path
if (-not $InstallDirFull) { $InstallDirFull = (Get-Location).Path }
$InstallDirFull = Join-Path $InstallDirFull ($InstallDir -replace '^\.\\', '' -replace '^\./', '')

$composePath = Join-Path $InstallDirFull $ComposeFile
$dockerDir = Join-Path $InstallDirFull 'docker'
$configPath = Join-Path $InstallDirFull $ConfigFile
$dataDir = Join-Path $InstallDirFull 'data'
$envPath = Join-Path $dataDir '.env'
$envTemplatePath = Join-Path $dockerDir 'hermes-env.example'
$secretsGeneratorPath = Join-Path $dockerDir 'generate-secrets.ps1'
$persistedConfigPath = Join-Path $dataDir 'config.yaml'
$existingInstall = Test-Path -LiteralPath $composePath

if ($existingInstall -and -not $Force) {
    Write-Log "Found existing install at $InstallDirFull"
    Write-Log 'Refreshing deployment files before recreating services...'
}

if ($Force -and (Test-Path $InstallDirFull)) {
    Write-Log "Force mode — removing existing $InstallDirFull (data/ will be preserved if it exists)"
    $existingData = $null
    if (Test-Path $dataDir) {
        $existingData = $dataDir
    }
    if ($existingData) {
        $tempData = Join-Path $InstallDirFull '..\_hermes_data_backup'
        if (Test-Path $tempData) { Remove-Item $tempData -Recurse -Force }
        Move-Item $existingData $tempData -Force
    }
    Remove-Item $InstallDirFull -Recurse -Force
    New-Item -ItemType Directory -Force -Path $InstallDirFull | Out-Null
    if ($existingData) {
        Move-Item $tempData $dataDir -Force
    }
} else {
    New-Item -ItemType Directory -Force -Path $InstallDirFull | Out-Null
}

Write-Log "Installing to: $InstallDirFull"

# ── Download required files ───────────────────────────────────────────────────
New-Item -ItemType Directory -Force -Path $dockerDir | Out-Null

Write-Log "Downloading $ComposeFile ..."
Save-FileFromUrl -Url "$RepoRawUrl/$ComposeFile" -OutPath $composePath

Write-Log "Downloading $ConfigFile ..."
Save-FileFromUrl -Url "$RepoRawUrl/$ConfigFile" -OutPath $configPath

Write-Log 'Downloading docker/hermes-env.example ...'
Save-FileFromUrl -Url $EnvTemplateUrl -OutPath $envTemplatePath

Write-Log 'Downloading docker/generate-secrets.ps1 ...'
Save-FileFromUrl -Url $SecretsGeneratorUrl -OutPath $secretsGeneratorPath

# ── Generate and validate required local credentials ───────────────────────────
New-Item -ItemType Directory -Force -Path $dataDir | Out-Null
Write-Log 'Generating required deployment credentials ...'
& $secretsGeneratorPath
Assert-RequiredCredentials -Path $envPath

# ── Migrate persisted security policy ──────────────────────────────────────────
$persistedMigration = @'
import os
from pathlib import Path

import yaml

path = Path("/opt/data/config.yaml")
with path.open(encoding="utf-8") as stream:
    loaded = yaml.safe_load(stream)
if loaded is None:
    cfg = {}
elif isinstance(loaded, dict):
    cfg = loaded
else:
    raise TypeError("data/config.yaml must contain a mapping")

changed = False

def required_mapping(parent, key, label):
    global changed
    if key not in parent:
        parent[key] = {}
        changed = True
    value = parent[key]
    if not isinstance(value, dict):
        raise TypeError(f"{label} must contain a mapping")
    return value

platforms = required_mapping(cfg, "platforms", "platforms")
weixin = required_mapping(platforms, "weixin", "platforms.weixin")
extra = required_mapping(weixin, "extra", "platforms.weixin.extra")
desired_extra = {
    "dm_policy": "disabled",
    "group_policy": "disabled",
    "base_url": "https://ilinkai.weixin.qq.com",
}
for key, value in desired_extra.items():
    if extra.get(key) != value:
        extra[key] = value
        changed = True

if "dashboard" in cfg:
    dashboard = cfg["dashboard"]
    if not isinstance(dashboard, dict):
        raise TypeError("dashboard must contain a mapping")
    if "basic_auth" in dashboard:
        basic_auth = dashboard["basic_auth"]
        if not isinstance(basic_auth, dict):
            raise TypeError("dashboard.basic_auth must contain a mapping")
        for key in ("username", "password", "password_hash", "secret"):
            if key in basic_auth:
                del basic_auth[key]
                changed = True
        if not basic_auth:
            del dashboard["basic_auth"]
            changed = True

if changed:
    temporary = path.with_name(f".{path.name}.migrating")
    try:
        with temporary.open("w", encoding="utf-8") as stream:
            yaml.safe_dump(cfg, stream, sort_keys=False, allow_unicode=True)
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()
    print("persisted config migrated")
else:
    print("persisted config already secure")
'@
$persistedMigrationBytes = [System.Text.Encoding]::UTF8.GetBytes($persistedMigration)
$persistedMigrationEncoded = [System.Convert]::ToBase64String($persistedMigrationBytes)
$persistedMigrationCommand = "import base64;exec(base64.b64decode('$persistedMigrationEncoded'))"

# ── Migrate, then pull and recreate ───────────────────────────────────────────
Push-Location $InstallDirFull
try {
    if (Test-Path -LiteralPath $persistedConfigPath) {
        Write-Log 'Migrating persisted security policy in data/config.yaml ...'
        Assert-RequiredCredentials -Path $envPath
        Invoke-Native {
            docker compose -f $ComposeFile run --rm --no-deps --no-TTY `
                --entrypoint= hermes-gateway python3 -c $persistedMigrationCommand
        } -Description 'persisted config migration'
    } else {
        Write-Log 'No persisted data/config.yaml found — first-run bootstrap will create it.'
    }

    Assert-RequiredCredentials -Path $envPath
    Write-Log "Refreshing the fork's GHCR-published Hermes image and recreating services..."
    Invoke-Native {
        docker compose -f $ComposeFile up -d --pull always --force-recreate --remove-orphans
    } -Description 'docker compose up'
} finally {
    Pop-Location
}

# ── Done ──────────────────────────────────────────────────────────────────────
Write-Host ''
if ($existingInstall -and -not $Force) {
    Write-Ok 'Hermes-Agent refreshed!'
} else {
    Write-Ok 'Hermes-Agent is up!'
}
Write-Host ''
Write-Host '  Web UI              : http://localhost:9119' -ForegroundColor Cyan
Write-Host '  WeChat gateway      : hermes-gateway (outbound only, no host port)' -ForegroundColor Cyan
Write-Host '  PostgreSQL          : localhost:5433' -ForegroundColor Cyan
Write-Host ''
Write-Host "  Install directory   : $InstallDirFull" -ForegroundColor Cyan
Write-Host '  Connect WeChat      : open http://localhost:9119 -> Channels -> Set up with QR' -ForegroundColor Cyan
Write-Host '  View logs           : docker compose -f docker-compose.upstream.yml logs -f' -ForegroundColor Cyan
Write-Host '  Stop all            : docker compose -f docker-compose.upstream.yml down' -ForegroundColor Cyan
Write-Host '  Routine update      : docker compose -f docker-compose.upstream.yml up -d --pull always --force-recreate --remove-orphans' -ForegroundColor Cyan
Write-Host ''
Write-Warn2 'Config lives in data/config.yaml — edit the model name or settings there.'
Write-Warn2 'Default model: nemotron-3.5-lightning:30b-a3b — change it in data/config.yaml'
Write-Warn2 'Vision model: qwen3.8:27b (for image analysis) — pull it with: ollama pull qwen3.8:27b'
Write-Warn2 'Ollama is reached at http://host.docker.internal:11434 — make sure it is running on the host.'