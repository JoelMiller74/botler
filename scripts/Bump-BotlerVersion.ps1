<#
.SYNOPSIS
    Bumps or sets the single-source-of-truth SemVer version in pyproject.toml.

.DESCRIPTION
    Updates `version = "X.Y.Z"` in pyproject.toml.
    Because Botler reads its version dynamically from pyproject.toml (and package metadata),
    updating this single file updates the Web UI pill, FastAPI OpenAPI version, and MCP clientInfo.
    When you bump manually in a PR/branch, the GitHub Actions workflow (.github/workflows/auto-version.yml)
    detects the change and skips auto-incrementing on merge to main.

.PARAMETER Part
    SemVer component to increment: patch (default), minor, or major. Ignored if -SetVersion is specified.

.PARAMETER SetVersion
    Explicit SemVer version string to set (e.g., "0.3.0").

.EXAMPLE
    ./scripts/Bump-BotlerVersion.ps1 -Part patch

.EXAMPLE
    ./scripts/Bump-BotlerVersion.ps1 -Part minor

.EXAMPLE
    ./scripts/Bump-BotlerVersion.ps1 -SetVersion 1.0.0
#>
[CmdletBinding()]
param(
    [ValidateSet('patch', 'minor', 'major')]
    [string]$Part = 'patch',
    [string]$SetVersion = ''
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$PyprojectPath = (Resolve-Path (Join-Path $PSScriptRoot '..\pyproject.toml')).Path
$content = Get-Content -Path $PyprojectPath -Raw -Encoding UTF8

$match = [regex]::Match($content, '(?m)^version\s*=\s*"(\d+)\.(\d+)\.(\d+)"')
if (-not $match.Success) {
    throw "Could not find a SemVer version = `"X.Y.Z`" entry in $PyprojectPath."
}

$major = [int]$match.Groups[1].Value
$minor = [int]$match.Groups[2].Value
$patch = [int]$match.Groups[3].Value
$current = "$major.$minor.$patch"

if (-not [string]::IsNullOrWhiteSpace($SetVersion)) {
    if ($SetVersion -notmatch '^\d+\.\d+\.\d+$') {
        throw "SetVersion must follow SemVer 'MAJOR.MINOR.PATCH' (e.g. '0.3.0'). Got: '$SetVersion'"
    }
    $next = $SetVersion
} else {
    switch ($Part) {
        'major' { $major++; $minor = 0; $patch = 0 }
        'minor' { $minor++; $patch = 0 }
        'patch' { $patch++ }
    }
    $next = "$major.$minor.$patch"
}

$updated = [regex]::Replace(
    $content,
    '(?m)^version\s*=\s*"\d+\.\d+\.\d+"',
    "version = `"$next`"",
    1
)

Set-Content -Path $PyprojectPath -Value $updated -Encoding UTF8 -NoNewline
Write-Host "[botler-version] Updated pyproject.toml: v$current -> v$next" -ForegroundColor Green
