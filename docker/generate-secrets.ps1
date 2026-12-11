#Requires -Version 5.1
[CmdletBinding()]
param(
    [string]$DataDir = '',
    [switch]$Rotate
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoDir = Split-Path -Parent $ScriptDir
if ([string]::IsNullOrWhiteSpace($DataDir)) {
    $DataDir = Join-Path $RepoDir 'data'
} else {
    $DataDir = [System.IO.Path]::GetFullPath($DataDir)
}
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

function Get-EnvDeclaration {
    param([string]$Line)

    if ($Line -match '^\s*(?:export\s+)?(?:([A-Za-z_][A-Za-z0-9_]*)|''([^'']+)'')\s*=(.*)$') {
        $name = if ($Matches[1]) { $Matches[1] } else { $Matches[2] }
        return [pscustomobject]@{
            Name = $name.TrimEnd()
            Value = $Matches[3]
            Line = $Line
        }
    }
    if ($Line -match '^\s*(?:export\s+)?(?:([A-Za-z_][A-Za-z0-9_]*)|''([^'']+)'')(?:\s+#.*)?\s*$') {
        $name = if ($Matches[1]) { $Matches[1] } else { $Matches[2] }
        return [pscustomobject]@{
            Name = $name
            Value = $null
            Line = $Line
        }
    }
    return $null
}

function Get-EnvDeclarations {
    param(
        [string[]]$Lines,
        [string]$Key
    )

    foreach ($line in $Lines) {
        $declaration = Get-EnvDeclaration -Line $line
        if ($declaration -and $declaration.Name -ceq $Key) {
            $declaration
        }
    }
}

function Test-PolicyIsCanonical {
    param(
        [string[]]$Lines,
        [string]$Key,
        [string]$Expected
    )

    $declarations = @(Get-EnvDeclarations -Lines $Lines -Key $Key)
    return $declarations.Count -eq 1 -and
        $declarations[0].Line -ceq "$Key=$Expected" -and
        $declarations[0].Value -ceq $Expected
}

function Test-CredentialIsUsable {
    param(
        [string[]]$Lines,
        [string]$Key
    )

    $declarations = @(Get-EnvDeclarations -Lines $Lines -Key $Key)
    if ($declarations.Count -ne 1 -or $null -eq $declarations[0].Value) {
        return $false
    }
    $value = $declarations[0].Value
    if ($declarations[0].Line -cne "$Key=$value") {
        return $false
    }
    $pattern = if ($Key -eq 'HERMES_DASHBOARD_BASIC_AUTH_USERNAME') {
        '^hermes-[0-9a-f]{16}$'
    } else {
        '^[0-9a-f]{64}$'
    }
    return [regex]::IsMatch($value, $pattern) -and
        $KnownPublicCredentialValues -cnotcontains $value
}

function Test-EnvHasMultilineStatement {
    param([string[]]$Lines)

    foreach ($line in $Lines) {
        $declaration = Get-EnvDeclaration -Line $line
        if ($null -eq $declaration -or $null -eq $declaration.Value) {
            continue
        }
        $value = $declaration.Value -replace '^[ \t]*', ''
        if ($value.Length -eq 0 -or
            $value[0] -ne '"' -and $value[0] -ne "'") {
            continue
        }
        $quote = $value[0]
        $closed = $false
        for ($index = 1; $index -lt $value.Length; $index++) {
            if ($value[$index] -eq '\') {
                $index++
            } elseif ($value[$index] -eq $quote) {
                $closed = $true
                break
            }
        }
        if (-not $closed) {
            return $true
        }
    }
    return $false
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
    Write-Log "Created $EnvFile from docker/hermes-env.example"
}

$lines = [System.IO.File]::ReadAllLines($EnvFile)
if (Test-EnvHasMultilineStatement -Lines $lines) {
    throw "[secrets] ERROR: ambiguous multiline dotenv statement; edit $EnvFile before generating credentials"
}
$values = @{}
$needsUpdate = $false
foreach ($key in $RequiredKeys) {
    $existingValues = @(Get-EnvDeclarations -Lines $lines -Key $key)
    if (-not $Rotate -and
        (Test-CredentialIsUsable -Lines $lines -Key $key)) {
        $values[$key] = $existingValues[0].Value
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
    $declaration = Get-EnvDeclaration -Line $line
    if (-not $declaration -or $ownedKeys -cnotcontains $declaration.Name) {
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
