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
    WEIXIN_DM_POLICY = 'disabled'
    WEIXIN_GROUP_POLICY = 'disabled'
    WEIXIN_BASE_URL = 'https://ilinkai.weixin.qq.com'
}
$KnownPublicCredentialValues = @(
    'admin'
    'hermes'
    '3f0d6858ecbec71417f5907d78d2f6c2618e7f57d89c4ebc6e6a71efeb5bc5cb'
    '28765d337208aa3c0b6671cb1969e8cad9c22d7b7967b216'
    '28765d337208aa3c0b6671cb1969e8cad9c22d7b7967b21628765d337208aa3c'
    'scrypt$16384$8$1$QJMs7wfRIelUP6tXKnzgTg==$d4nrKch8xCpKe5pV5hGK5S+CnJrLLF8idO56e58Tlhw='
)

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

function Get-EnvValues {
    param(
        [string[]]$Lines,
        [string]$Key
    )

    foreach ($line in $Lines) {
        $assignment = Get-EnvAssignment -Line $line
        if ($assignment -and $assignment.Name -eq $Key) {
            $assignment.Value
        }
    }
}

function Test-PolicyIsCanonical {
    param(
        [string[]]$Lines,
        [string]$Key,
        [string]$Expected
    )

    $assignments = @(
        foreach ($line in $Lines) {
            $assignment = Get-EnvAssignment -Line $line
            if ($assignment -and $assignment.Name -eq $Key) {
                [pscustomobject]@{
                    Line = $line
                    Value = $assignment.Value
                }
            }
        }
    )
    return $assignments.Count -eq 1 -and
        $assignments[0].Line -ceq "$Key=$Expected" -and
        $assignments[0].Value -ceq $Expected
}

function ConvertTo-EnvValue {
    param([string]$Value)

    $trimmed = $Value.Trim()
    if ($trimmed.Length -ge 2) {
        $first = $trimmed[0]
        $last = $trimmed[$trimmed.Length - 1]
        if (($first -eq '"' -and $last -eq '"') -or ($first -eq "'" -and $last -eq "'")) {
            return $trimmed.Substring(1, $trimmed.Length - 2)
        }
    }
    return $trimmed
}

function Test-CredentialIsUsable {
    param([string]$Value)

    $normalized = ConvertTo-EnvValue -Value $Value
    if ([string]::IsNullOrWhiteSpace($normalized)) {
        return $false
    }
    return $KnownPublicCredentialValues -notcontains $normalized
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
    $existingValues = @(Get-EnvValues -Lines $lines -Key $key)
    if (-not $Rotate -and
        $existingValues.Count -eq 1 -and
        (Test-CredentialIsUsable -Value $existingValues[0])) {
        $values[$key] = $existingValues[0]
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
