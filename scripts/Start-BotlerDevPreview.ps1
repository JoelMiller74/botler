<#
.SYNOPSIS
    Runs Botler locally via uv + Uvicorn with live reload for rapid UI/code iteration.

.DESCRIPTION
    Repeatable local dev preview workflow for Botler:
      1. Verifies `uv` is available in PATH.
      2. Prepares an isolated temporary SQLite data directory ($env:TEMP\botler-preview-data).
      3. Generates an ephemeral in-memory session secret (no hardcoded credentials).
      4. Launches `uv run --prerelease=if-necessary-or-explicit uvicorn botler.app:app --reload`.
      5. Opens http://localhost:<Port> once the server is listening (unless -NoBrowser).

.PARAMETER Port
    Local port to listen on (default: 8200).

.PARAMETER AuthMode
    Botler auth mode: 'local' (shows Login Gate; one-time admin password logged on first boot)
    or 'open_lan' (bypasses login for instant UI browsing). Default: 'local'.

.PARAMETER AdminPassword
    Optional bootstrap admin password (or set $env:BOTLER_ADMIN_PASSWORD).
    Only used when initializing a fresh preview database.

.PARAMETER ResetData
    Delete the temporary preview SQLite database before starting for a clean first boot.

.PARAMETER NoBrowser
    Do not automatically launch the default web browser.

.EXAMPLE
    ./scripts/Start-BotlerDevPreview.ps1

.EXAMPLE
    ./scripts/Start-BotlerDevPreview.ps1 -AuthMode open_lan -ResetData
#>
[CmdletBinding()]
param(
    [int]$Port = 8200,
    [ValidateSet('local', 'open_lan')]
    [string]$AuthMode = 'local',
    [string]$AdminPassword = $env:BOTLER_ADMIN_PASSWORD,
    [switch]$ResetData,
    [switch]$NoBrowser
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$BotlerRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$DataDir = Join-Path ([System.IO.Path]::GetTempPath()) 'botler-preview-data'
$McpConfig = Join-Path $BotlerRoot 'mcp_servers.json'
$PreviewUrl = "http://localhost:$Port"

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    throw 'uv CLI not found in PATH. Install uv (https://docs.astral.sh/uv/) or use Start-BotlerDockerPreview.ps1.'
}

if ($ResetData -and (Test-Path $DataDir)) {
    Write-Host "[botler-dev] Resetting preview data directory: $DataDir" -ForegroundColor Yellow
    Remove-Item -Path $DataDir -Recurse -Force
}

if (-not (Test-Path $DataDir)) {
    New-Item -ItemType Directory -Path $DataDir -Force | Out-Null
}

# Generate a fresh ephemeral 32-byte hex session secret in memory
$bytes = [byte[]]::new(32)
[System.Security.Cryptography.RandomNumberGenerator]::Fill($bytes)
$sessionSecret = ([Convert]::ToHexString($bytes)).ToLowerInvariant()

# Save prior environment values so we restore cleanly on exit
$envBackup = @{
    BOTLER_DATA_DIR       = $env:BOTLER_DATA_DIR
    MCP_SERVERS_CONFIG    = $env:MCP_SERVERS_CONFIG
    BOTLER_AUTH_MODE      = $env:BOTLER_AUTH_MODE
    BOTLER_SESSION_SECRET = $env:BOTLER_SESSION_SECRET
    BOTLER_ADMIN_PASSWORD = $env:BOTLER_ADMIN_PASSWORD
}

$env:BOTLER_DATA_DIR = $DataDir
$env:MCP_SERVERS_CONFIG = $McpConfig
$env:BOTLER_AUTH_MODE = $AuthMode
$env:BOTLER_SESSION_SECRET = $sessionSecret
if (-not [string]::IsNullOrWhiteSpace($AdminPassword)) {
    $env:BOTLER_ADMIN_PASSWORD = $AdminPassword
} else {
    Remove-Item Env:BOTLER_ADMIN_PASSWORD -ErrorAction SilentlyContinue
}

if (-not $NoBrowser) {
    $null = Start-Job -ScriptBlock {
        param([string]$Url)
        $healthUrl = "$Url/healthz"
        for ($i = 0; $i -lt 60; $i++) {
            Start-Sleep -Milliseconds 500
            try {
                $resp = Invoke-WebRequest -Uri $healthUrl -Method Get -TimeoutSec 2 -ErrorAction Stop
                if ($resp.StatusCode -eq 200) {
                    Start-Process $Url
                    break
                }
            } catch {
                # Server still starting
            }
        }
    } -ArgumentList $PreviewUrl
}

Write-Host "[botler-dev] Starting live-reload server at $PreviewUrl (AuthMode=$AuthMode)" -ForegroundColor Green
Write-Host "[botler-dev] Preview SQLite data dir: $DataDir" -ForegroundColor DarkGray
if ($AuthMode -eq 'local' -and [string]::IsNullOrWhiteSpace($AdminPassword)) {
    Write-Host '[botler-dev] On first boot, watch the log below for the generated admin password (or pass -ResetData).' -ForegroundColor Yellow
}
Write-Host '[botler-dev] Edit files under src/botler/static/ and refresh your browser. Press Ctrl+C to stop.' -ForegroundColor DarkGray

Push-Location $BotlerRoot
try {
    uv run --prerelease=if-necessary-or-explicit uvicorn botler.app:app --host 127.0.0.1 --port $Port --reload
} finally {
    Pop-Location
    Get-Job -ErrorAction SilentlyContinue | Remove-Job -Force -ErrorAction SilentlyContinue
    foreach ($key in $envBackup.Keys) {
        if ($null -eq $envBackup[$key]) {
            Remove-Item "Env:$key" -ErrorAction SilentlyContinue
        } else {
            Set-Item "Env:$key" -Value $envBackup[$key]
        }
    }
}
