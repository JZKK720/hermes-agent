<#
.SYNOPSIS
    docker/deploy-noclone.ps1 — No-clone installer for the JZKK720/hermes-agent fork (Windows)

.DESCRIPTION
    Installs the Hermes stack on a fresh Windows machine WITHOUT cloning the
    full repository. Downloads the current Compose, config, env template, and
    deployment security scripts, then pulls and recreates the stack from the
    fork's published GHCR image.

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
    2. Downloads docker-compose.windows.yml and the current deployment templates
    3. Generates and validates all required credentials in %USERPROFILE%\.hermes\.env
    4. Migrates the authoritative %USERPROFILE%\.hermes state with the pinned image
    5. Pulls and recreates the stack from the fork's GHCR-published image:
       docker compose -f docker-compose.windows.yml up -d --pull always --force-recreate --remove-orphans

.PARAMETER InstallDir
    Directory to install into. Defaults to ".\hermes-agent" in the current location.
    Relative, drive-rooted, and UNC paths are supported.

.PARAMETER Force
    Refresh deployment-owned files in an existing install directory without
    deleting persistent Windows state under %USERPROFILE%\.hermes.

.PARAMETER MigrationScriptUrl
    Override the raw URL for docker/migrate-deployment-security.py.

.EXAMPLE
    # Default install
    irm https://raw.githubusercontent.com/JZKK720/hermes-agent/main/docker/deploy-noclone.ps1 | iex

.EXAMPLE
    # Custom install directory
    & ([scriptblock]::Create((irm https://raw.githubusercontent.com/JZKK720/hermes-agent/main/docker/deploy-noclone.ps1))) -InstallDir C:\hermes

.EXAMPLE
    # Run from a saved copy
    powershell -ExecutionPolicy Bypass -File docker/deploy-noclone.ps1 -InstallDir C:\hermes
#>

#Requires -Version 5.1
[CmdletBinding()]
param(
    [string]$InstallDir = '.\hermes-agent',
    [string]$RepoRawUrl = 'https://raw.githubusercontent.com/JZKK720/hermes-agent/main',
    [string]$ComposeFile = 'docker-compose.windows.yml',
    [string]$ConfigFile = 'docker/hermes-config.yaml',
    [string]$EnvTemplateUrl = '',
    [string]$SecretsGeneratorUrl = '',
    [string]$MigrationScriptUrl = '',
    [switch]$Force
)

$ErrorActionPreference = 'Stop'

if ($ComposeFile -cne 'docker-compose.windows.yml') {
    throw '[hermes] ERROR: The native Windows installer supports only docker-compose.windows.yml and %USERPROFILE%\.hermes.'
}

$PinnedForkImage = 'ghcr.io/jzkk720/hermes-agent:v1.1.1-198.g27e49c3@sha256:5b0c60efd8af3a0ed69c2523d49e71abebe5e078220c8c83bb439bfb8f7d3b15'
$RepoRawUrl = $RepoRawUrl.TrimEnd('/')
if (-not $EnvTemplateUrl) { $EnvTemplateUrl = "$RepoRawUrl/docker/hermes-env.example" }
if (-not $SecretsGeneratorUrl) { $SecretsGeneratorUrl = "$RepoRawUrl/docker/generate-secrets.ps1" }
if (-not $MigrationScriptUrl) { $MigrationScriptUrl = "$RepoRawUrl/docker/migrate-deployment-security.py" }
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
$CredentialPatterns = @{
    HERMES_DASHBOARD_BASIC_AUTH_USERNAME = '^hermes-[0-9a-f]{16}$'
    API_SERVER_KEY = '^[0-9a-f]{64}$'
    HERMES_DASHBOARD_BASIC_AUTH_PASSWORD = '^[0-9a-f]{64}$'
    HERMES_DASHBOARD_BASIC_AUTH_SECRET = '^[0-9a-f]{64}$'
}
$PolicyValues = [ordered]@{
    WEIXIN_ALLOW_ALL_USERS = '0'
    GATEWAY_ALLOW_ALL_USERS = 'false'
    WEIXIN_DM_POLICY = 'disabled'
    WEIXIN_GROUP_POLICY = 'disabled'
    WEIXIN_BASE_URL = 'https://ilinkai.weixin.qq.com'
}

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

function Get-EnvDeclarations {
    param(
        [string[]]$Lines,
        [string]$Key
    )

    foreach ($line in $Lines) {
        if ($line -match '^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$' -and
            $Matches[1] -ceq $Key) {
            [pscustomobject]@{
                Value = $Matches[2]
                Line = $line
            }
        } elseif ($line -match '^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)(?:\s+#.*)?\s*$' -and
            $Matches[1] -ceq $Key) {
            [pscustomobject]@{
                Value = $null
                Line = $line
            }
        }
    }
}

function Assert-RequiredCredentials {
    param([string]$Path)

    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        Write-Die "Required credential file is missing: $Path"
    }
    $lines = [System.IO.File]::ReadAllLines($Path)
    foreach ($key in $RequiredCredentialKeys) {
        $declarations = @(Get-EnvDeclarations -Lines $lines -Key $key)
        if ($declarations.Count -ne 1 -or $null -eq $declarations[0].Value) {
            Write-Die "Required credential $key is missing or duplicated in $Path"
        }
        $value = $declarations[0].Value
        if ($declarations[0].Line -cne "$key=$value" -or
            -not [regex]::IsMatch($value, $CredentialPatterns[$key]) -or
            $KnownPublicCredentialValues -contains $value) {
            Write-Die "Required credential $key is not a canonical generated value in $Path"
        }
    }
}

function Assert-DeploymentPolicy {
    param([string]$Path)

    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        Write-Die "Required credential file is missing: $Path"
    }
    $lines = [System.IO.File]::ReadAllLines($Path)
    foreach ($entry in $PolicyValues.GetEnumerator()) {
        $declarations = @(Get-EnvDeclarations -Lines $lines -Key $entry.Key)
        if ($declarations.Count -ne 1 -or
            $declarations[0].Line -cne "$($entry.Key)=$($entry.Value)" -or
            $declarations[0].Value -cne $entry.Value) {
            Write-Die "Deployment policy $($entry.Key) is not canonical in $Path"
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
try {
    if ([System.IO.Path]::IsPathRooted($InstallDir)) {
        $InstallDirFull = [System.IO.Path]::GetFullPath($InstallDir)
    } else {
        $InstallDirFull = [System.IO.Path]::GetFullPath(
            (Join-Path (Get-Location).ProviderPath $InstallDir)
        )
    }
} catch {
    Write-Die "Could not resolve InstallDir '$InstallDir': $($_.Exception.Message)"
}

$composePath = Join-Path $InstallDirFull $ComposeFile
$dockerDir = Join-Path $InstallDirFull 'docker'
$configPath = Join-Path $InstallDirFull $ConfigFile
if (-not $env:USERPROFILE) {
    Write-Die 'USERPROFILE is not set; the Windows deployment state directory cannot be resolved.'
}
$dataDir = Join-Path $env:USERPROFILE '.hermes'
$legacyDataDir = Join-Path $InstallDirFull 'data'
$envPath = Join-Path $dataDir '.env'
$envTemplatePath = Join-Path $dockerDir 'hermes-env.example'
$secretsGeneratorPath = Join-Path $dockerDir 'generate-secrets.ps1'
$migrationScriptPath = Join-Path $dockerDir 'migrate-deployment-security.py'
$existingInstall = Test-Path -LiteralPath $composePath

if ($existingInstall -and -not $Force) {
    Write-Log "Found existing install at $InstallDirFull"
    Write-Log 'Refreshing deployment files before recreating services...'
}

if ($Force -and (Test-Path $InstallDirFull)) {
    Write-Log "Force mode — refreshing $InstallDirFull; persisted Windows state remains in $dataDir"
}
New-Item -ItemType Directory -Force -Path $InstallDirFull | Out-Null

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

Write-Log 'Downloading docker/migrate-deployment-security.py ...'
Save-FileFromUrl -Url $MigrationScriptUrl -OutPath $migrationScriptPath

# ── Generate and validate required local credentials ───────────────────────────
if (-not (Test-Path -LiteralPath $dataDir) -and
    (Test-Path -LiteralPath $legacyDataDir -PathType Container)) {
    New-Item -ItemType Directory -Force -Path $dataDir | Out-Null
    Get-ChildItem -LiteralPath $legacyDataDir -Force |
        Copy-Item -Destination $dataDir -Recurse -Force
    Write-Log "Imported existing repository-local Windows state into $dataDir"
} else {
    New-Item -ItemType Directory -Force -Path $dataDir | Out-Null
}
if (-not (Test-Path -LiteralPath $envPath -PathType Leaf)) {
    $legacyEnvPath = Join-Path $legacyDataDir '.env'
    if (Test-Path -LiteralPath $legacyEnvPath -PathType Leaf) {
        Copy-Item -LiteralPath $legacyEnvPath -Destination $envPath
        Write-Log "Imported the existing Windows credential file into $dataDir"
    }
}
Write-Log 'Generating required deployment credentials ...'
$powerShellExecutable = Get-CurrentPowerShellExecutable
Invoke-Native {
    & $powerShellExecutable -NoProfile -NonInteractive -ExecutionPolicy Bypass `
        -File $secretsGeneratorPath -DataDir $dataDir
} -Description 'credential generation'
Assert-RequiredCredentials -Path $envPath
Assert-DeploymentPolicy -Path $envPath

# ── Migrate, then pull and recreate ───────────────────────────────────────────
Push-Location $InstallDirFull
try {
    Write-Log 'Validating and migrating persisted deployment security state ...'
    Assert-RequiredCredentials -Path $envPath
    $migrationScript = (Resolve-Path -LiteralPath $migrationScriptPath).Path
    $migrationVolume = "${migrationScript}:/opt/migrate-deployment-security.py:ro"
    $hadForkImageOverride = Test-Path Env:HERMES_FORK_IMAGE
    $forkImageOverride = $env:HERMES_FORK_IMAGE
    $env:HERMES_FORK_IMAGE = $PinnedForkImage
    try {
        Invoke-Native {
            docker compose -f $ComposeFile run --rm --no-deps --no-TTY `
                --entrypoint= --volume $migrationVolume gateway `
                python3 /opt/migrate-deployment-security.py --data-dir /opt/data
        } -Description 'persisted security migration'
    } finally {
        if ($hadForkImageOverride) {
            $env:HERMES_FORK_IMAGE = $forkImageOverride
        } else {
            $env:HERMES_FORK_IMAGE = $PinnedForkImage
        }
    }

    Assert-RequiredCredentials -Path $envPath
    Assert-DeploymentPolicy -Path $envPath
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
Write-Host '  WeChat gateway      : gateway (outbound only, no host port)' -ForegroundColor Cyan
Write-Host ''
Write-Host "  Install directory   : $InstallDirFull" -ForegroundColor Cyan
Write-Host '  Connect WeChat      : open http://localhost:9119 -> Channels -> Set up with QR' -ForegroundColor Cyan
Write-Host '  View logs           : docker compose -f docker-compose.windows.yml logs -f' -ForegroundColor Cyan
Write-Host '  Stop all            : docker compose -f docker-compose.windows.yml down' -ForegroundColor Cyan
Write-Host '  Routine update      : docker compose -f docker-compose.windows.yml up -d --pull always --force-recreate --remove-orphans' -ForegroundColor Cyan
Write-Host ''
Write-Warn2 'State and config live in %USERPROFILE%\.hermes; do not use the repository data directory for this lane.'
Write-Warn2 'Default model: nemotron-3.5-lightning:30b-a3b — change it in %USERPROFILE%\.hermes\config.yaml'
Write-Warn2 'Vision model: qwen3.8:27b (for image analysis) — pull it with: ollama pull qwen3.8:27b'
Write-Warn2 'Ollama is reached at http://host.docker.internal:11434 — make sure it is running on the host.'