#Requires -Version 5.1
[CmdletBinding()]
param(
    [switch]$Rotate
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoDir = Split-Path -Parent $ScriptDir
$DataDir = Join-Path $RepoDir 'data'
$EnvFile = Join-Path $DataDir '.env'
$EnvTemplate = Join-Path $ScriptDir 'hermes-env.example'
$RequiredKeys = @(
    'API_SERVER_KEY',
    'HERMES_DASHBOARD_BASIC_AUTH_USERNAME',
    'HERMES_DASHBOARD_BASIC_AUTH_PASSWORD',
    'HERMES_DASHBOARD_BASIC_AUTH_SECRET'
)
$PolicyValues = [ordered]@{
    WEIXIN_ALLOW_ALL_USERS = '0'
    GATEWAY_ALLOW_ALL_USERS = 'false'
}

function Write-Log {
    param([string]$Message)
    Write-Host "[secrets] $Message"
}

function Assert-NotReparsePoint {
    param(
        [string]$Path,
        [string]$Description
    )

    if (Test-Path -LiteralPath $Path) {
        $item = Get-Item -LiteralPath $Path -Force
        if (($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
            throw "[secrets] ERROR: refusing symlinked ${Description}: $Path"
        }
    }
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

function Get-EnvValue {
    param(
        [string[]]$Lines,
        [string]$Key
    )

    $value = ''
    foreach ($line in $Lines) {
        $assignment = Get-EnvAssignment -Line $line
        if ($assignment -and $assignment.Name -eq $Key) {
            $value = $assignment.Value
        }
    }
    return $value
}

function Test-PolicyIsCanonical {
    param(
        [string[]]$Lines,
        [string]$Key,
        [string]$Expected
    )

    $values = @(
        foreach ($line in $Lines) {
            $assignment = Get-EnvAssignment -Line $line
            if ($assignment -and $assignment.Name -eq $Key) {
                $assignment.Value
            }
        }
    )
    return $values.Count -eq 1 -and $values[0] -ceq $Expected
}

function Test-CredentialIsSet {
    param([string]$Value)

    if ($Value -eq '""' -or $Value -eq "''") {
        return $false
    }
    return -not [string]::IsNullOrWhiteSpace($Value)
}

function New-RandomHex {
    param([int]$ByteCount)

    $bytes = [byte[]]::new($ByteCount)
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try {
        $rng.GetBytes($bytes)
    } finally {
        $rng.Dispose()
    }
    return [System.BitConverter]::ToString($bytes).Replace('-', '').ToLowerInvariant()
}

function New-CredentialValue {
    param([string]$Key)

    switch ($Key) {
        'HERMES_DASHBOARD_BASIC_AUTH_USERNAME' {
            return "hermes-$(New-RandomHex -ByteCount 8)"
        }
        { $_ -in @(
            'API_SERVER_KEY',
            'HERMES_DASHBOARD_BASIC_AUTH_PASSWORD',
            'HERMES_DASHBOARD_BASIC_AUTH_SECRET'
        ) } {
            return New-RandomHex -ByteCount 32
        }
        default {
            throw "[secrets] ERROR: unknown owned credential: $Key"
        }
    }
}

Assert-NotReparsePoint -Path $DataDir -Description 'data directory'
New-Item -ItemType Directory -Force -Path $DataDir | Out-Null
Assert-NotReparsePoint -Path $DataDir -Description 'data directory'
Assert-NotReparsePoint -Path $EnvFile -Description 'credential file'

if (-not (Test-Path -LiteralPath $EnvFile -PathType Leaf)) {
    if (-not (Test-Path -LiteralPath $EnvTemplate -PathType Leaf)) {
        throw "[secrets] ERROR: missing credential template: $EnvTemplate"
    }
    Copy-Item -LiteralPath $EnvTemplate -Destination $EnvFile
    Write-Log 'Created data/.env from docker/hermes-env.example'
}

$lines = [System.IO.File]::ReadAllLines($EnvFile)
$values = @{}
$needsUpdate = $false
foreach ($key in $RequiredKeys) {
    $existing = Get-EnvValue -Lines $lines -Key $key
    if (-not $Rotate -and (Test-CredentialIsSet -Value $existing)) {
        $values[$key] = $existing
    } else {
        $values[$key] = New-CredentialValue -Key $key
        $needsUpdate = $true
    }
}
foreach ($entry in $PolicyValues.GetEnumerator()) {
    if (-not (Test-PolicyIsCanonical -Lines $lines -Key $entry.Key -Expected $entry.Value)) {
        $needsUpdate = $true
    }
}

if (-not $needsUpdate) {
    Write-Log 'Required credentials and secure deployment policy already exist; nothing was changed'
    return
}

$ownedKeys = @($RequiredKeys) + @($PolicyValues.Keys)
$retained = [System.Collections.Generic.List[string]]::new()
foreach ($line in $lines) {
    $assignment = Get-EnvAssignment -Line $line
    if (-not $assignment -or $ownedKeys -notcontains $assignment.Name) {
        [void]$retained.Add($line)
    }
}

$outputLines = [System.Collections.Generic.List[string]]::new()
foreach ($line in $retained) {
    [void]$outputLines.Add($line)
}
foreach ($key in $RequiredKeys) {
    [void]$outputLines.Add("$key=$($values[$key])")
}
foreach ($entry in $PolicyValues.GetEnumerator()) {
    [void]$outputLines.Add("$($entry.Key)=$($entry.Value)")
}

$tempFile = Join-Path $DataDir ('.env.generated.' + [guid]::NewGuid().ToString('N'))
$backupFile = Join-Path $DataDir ('.env.previous.' + [guid]::NewGuid().ToString('N'))
$utf8NoBom = [System.Text.UTF8Encoding]::new($false)
try {
    [System.IO.File]::WriteAllLines($tempFile, [string[]]$outputLines.ToArray(), $utf8NoBom)
    [System.IO.File]::Replace($tempFile, $EnvFile, $backupFile, $true)
} finally {
    if (Test-Path -LiteralPath $tempFile) {
        Remove-Item -LiteralPath $tempFile -Force
    }
    if (Test-Path -LiteralPath $backupFile) {
        Remove-Item -LiteralPath $backupFile -Force
    }
}

if ($Rotate) {
    Write-Log 'Rotated required API and dashboard credentials'
} else {
    Write-Log 'Updated required credentials and secure deployment policy'
}
