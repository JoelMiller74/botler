<#
.SYNOPSIS
    Builds and runs the Botler Docker image locally for UI and functional preview.

.DESCRIPTION
    Repeatable local preview workflow for Botler:
      1. Verifies Docker CLI and daemon availability.
      2. Builds the production Docker image (`botler:preview`) from Dockerfile.
      3. Stops/removes any prior `botler-preview` container.
      4. Generates an ephemeral in-memory session secret (no hardcoded credentials).
      5. Starts the container on 127.0.0.1:<Port> and opens http://localhost:<Port> once ready.
      6. Streams container logs in the foreground; press Ctrl+C to stop and auto-remove.

.PARAMETER Port
    Local host port to bind (default: 8200).

.PARAMETER AuthMode
    Botler auth mode: 'local' (shows Login Gate; one-time admin password logged on boot)
    or 'open_lan' (bypasses login for instant UI browsing). Default: 'local'.

.PARAMETER AdminPassword
    Optional bootstrap admin password (or set $env:BOTLER_ADMIN_PASSWORD).
    If omitted, Botler generates and logs a one-time random password on first boot.

.PARAMETER SkipBuild
    Skip `docker build` and reuse the existing `botler:preview` image.

.PARAMETER NoBrowser
    Do not automatically launch the default web browser.

.EXAMPLE
    ./scripts/Start-BotlerDockerPreview.ps1

.EXAMPLE
    ./scripts/Start-BotlerDockerPreview.ps1 -AuthMode open_lan -Port 8201
#>
[CmdletBinding()]
param(
    [int]$Port = 8200,
    [ValidateSet('local', 'open_lan')]
    [string]$AuthMode = 'local',
    [string]$AdminPassword = $env:BOTLER_ADMIN_PASSWORD,
    [switch]$SkipBuild,
    [switch]$NoBrowser
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$BotlerRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$ImageTag = 'botler:preview'
$ContainerName = 'botler-preview'
$PreviewUrl = "http://localhost:$Port"

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    throw 'Docker CLI not found in PATH. Install Docker Desktop or use Start-BotlerDevPreview.ps1.'
}

docker info *> $null
if ($LASTEXITCODE -ne 0) {
    throw 'Docker daemon is not running. Start Docker Desktop and try again.'
}

if (-not $SkipBuild) {
    Write-Host "[botler-preview] Building Docker image '$ImageTag' from $BotlerRoot..." -ForegroundColor Cyan
    docker build -t $ImageTag $BotlerRoot
    if ($LASTEXITCODE -ne 0) {
        throw "Docker build failed with exit code $LASTEXITCODE."
    }
}

$existing = docker ps -aq --filter "name=^/${ContainerName}$"
if ($existing) {
    Write-Host "[botler-preview] Removing previous '$ContainerName' container..." -ForegroundColor DarkGray
    docker rm -f $ContainerName *> $null
}

# Generate a fresh ephemeral 32-byte hex session secret in memory
$bytes = [byte[]]::new(32)
[System.Security.Cryptography.RandomNumberGenerator]::Fill($bytes)
$sessionSecret = ([Convert]::ToHexString($bytes)).ToLowerInvariant()

$runArgs = @(
    'run', '--rm',
    '--name', $ContainerName,
    '-p', "127.0.0.1:${Port}:8200",
    '-e', "BOTLER_AUTH_MODE=$AuthMode",
    '-e', "BOTLER_SESSION_SECRET=$sessionSecret"
)

if (-not [string]::IsNullOrWhiteSpace($AdminPassword)) {
    $runArgs += @('-e', "BOTLER_ADMIN_PASSWORD=$AdminPassword")
}

$runArgs += $ImageTag

if (-not $NoBrowser) {
    $null = Start-Job -ScriptBlock {
        param([string]$Url)
        $healthUrl = "$Url/healthz"
        for ($i = 0; $i -lt 45; $i++) {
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

Write-Host "[botler-preview] Starting container on $PreviewUrl (AuthMode=$AuthMode)..." -ForegroundColor Green
if ($AuthMode -eq 'local' -and [string]::IsNullOrWhiteSpace($AdminPassword)) {
    Write-Host '[botler-preview] Watch the boot log below for the one-time generated admin password.' -ForegroundColor Yellow
}
Write-Host '[botler-preview] Press Ctrl+C to stop and remove the preview container.' -ForegroundColor DarkGray

try {
    docker @runArgs
} finally {
    Get-Job -ErrorAction SilentlyContinue | Remove-Job -Force -ErrorAction SilentlyContinue
    $stillRunning = docker ps -q --filter "name=^/${ContainerName}$"
    if ($stillRunning) {
        docker rm -f $ContainerName *> $null
    }
}
