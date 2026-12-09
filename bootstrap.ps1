<#
.SYNOPSIS
    Windows bootstrap for Thiago's Personal Workstation & AI Development Setup.
.DESCRIPTION
    Installs Git and mise via winget (when missing), provisions Python via mise
    (avoiding duplicate system Python installs), configures mise shims on User PATH,
    and executes setup.py passing through any CLI arguments.
.EXAMPLE
    .\bootstrap.ps1
    .\bootstrap.ps1 --agents antigravity
    .\bootstrap.ps1 --agents both --with-kunchenguid
#>

$ErrorActionPreference = "Stop"
try {
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
    $OutputEncoding = [System.Text.Encoding]::UTF8
} catch {}

function Write-Info($msg)    { Write-Host "  -> $msg" -ForegroundColor Cyan }
function Write-Ok($msg)      { Write-Host "  [OK] $msg" -ForegroundColor Green }
function Write-WarnMsg($msg) { Write-Host "  [WARN] $msg" -ForegroundColor Yellow }
function Write-ErrMsg($msg)  { Write-Host "  [ERR] $msg" -ForegroundColor Red }

function Refresh-SessionPath {
    $machinePath = [Environment]::GetEnvironmentVariable("Path", "Machine")
    $userPath = [Environment]::GetEnvironmentVariable("Path", "User")
    $shimsDir = Join-Path $env:LOCALAPPDATA "mise\shims"
    $parts = @()
    if (Test-Path $shimsDir) { $parts += $shimsDir }
    if ($userPath) { $parts += ($userPath -split ";") }
    if ($machinePath) { $parts += ($machinePath -split ";") }
    $env:Path = ($parts | Where-Object { $_ -and $_.Trim() -ne "" } | Select-Object -Unique) -join ";"
}

function Ensure-UserPathEntry($dirPath, [switch]$Prepend) {
    $currentUserPath = [Environment]::GetEnvironmentVariable("Path", "User")
    $entries = @()
    if ($currentUserPath) {
        $entries = @($currentUserPath -split ";" | Where-Object { $_ -and $_.Trim() -ne "" })
    }
    $normalized = $dirPath.TrimEnd("\").ToLowerInvariant()
    $filtered = @($entries | Where-Object { $_.TrimEnd("\").ToLowerInvariant() -ne $normalized })

    if ($Prepend) {
        if ($entries.Count -gt 0 -and $entries[0].TrimEnd("\").ToLowerInvariant() -eq $normalized) {
            return
        }
        $newPath = (@($dirPath) + $filtered) -join ";"
        [Environment]::SetEnvironmentVariable("Path", $newPath, "User")
        Write-Ok "Prepended $dirPath to User PATH (takes precedence over WindowsApps stubs)"
    } else {
        if ($filtered.Count -lt $entries.Count) {
            return
        }
        $newPath = ($entries + @($dirPath)) -join ";"
        [Environment]::SetEnvironmentVariable("Path", $newPath, "User")
        Write-Ok "Added $dirPath to User PATH"
    }
}

function Find-MiseExe {
    Refresh-SessionPath
    $cmd = Get-Command mise -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }

    $candidates = @(
        (Join-Path $env:LOCALAPPDATA "Microsoft\WinGet\Links\mise.exe"),
        (Join-Path $env:LOCALAPPDATA "mise\bin\mise.exe")
    )
    foreach ($candidate in $candidates) {
        if (Test-Path $candidate) { return $candidate }
    }

    $wingetPkg = Get-ChildItem -Path (Join-Path $env:LOCALAPPDATA "Microsoft\WinGet\Packages") -Directory -Filter "jdx.mise_*" -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($wingetPkg) {
        $pkgMise = Join-Path $wingetPkg.FullName "mise\bin\mise.exe"
        if (Test-Path $pkgMise) { return $pkgMise }
    }
    return $null
}

Write-Host ""
Write-Host "========================================" -ForegroundColor Magenta
Write-Host "  Personal System Setup - Windows Bootstrap" -ForegroundColor Magenta
Write-Host "========================================" -ForegroundColor Magenta
Write-Host ""

if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
    Write-ErrMsg "winget was not found. Install 'App Installer' from the Microsoft Store and try again."
    exit 1
}

function Test-IsAdmin {
    try {
        $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
        $principal = New-Object Security.Principal.WindowsPrincipal($identity)
        return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    } catch {
        return $false
    }
}

# 1. Ensure Git is installed
Refresh-SessionPath
$gitCmd = Get-Command git -ErrorAction SilentlyContinue
if ($gitCmd -or (Test-Path "C:\Program Files\Git\cmd\git.exe")) {
    Write-Ok "Git is already installed."
} elseif (-not (Test-IsAdmin) -and [Console]::IsInputRedirected) {
    Write-WarnMsg "Skipping Git.Git in non-interactive non-elevated session (requires Administrator/UAC)."
} else {
    Write-Info "Installing Git via winget..."
    winget install --id Git.Git -e --source winget --silent --accept-package-agreements --accept-source-agreements
    if ($LASTEXITCODE -eq 0) {
        Refresh-SessionPath
        Write-Ok "Git installed successfully."
    } else {
        Write-WarnMsg "Git install via winget exited with code $LASTEXITCODE (it may require accepting a UAC prompt or running as Administrator)."
    }
}

# 2. Ensure mise is installed
$miseExe = Find-MiseExe
if ($miseExe) {
    Write-Ok "mise is already installed ($miseExe)."
} else {
    Write-Info "Installing mise via winget..."
    winget install --id jdx.mise -e --source winget --silent --accept-package-agreements --accept-source-agreements
    if ($LASTEXITCODE -ne 0) {
        Write-ErrMsg "Failed to install mise via winget (exit code $LASTEXITCODE)."
        exit 1
    }
    $miseExe = Find-MiseExe
    if (-not $miseExe) {
        Write-ErrMsg "mise was installed, but mise.exe could not be located. Open a new terminal and re-run bootstrap.ps1."
        exit 1
    }
    Write-Ok "mise installed successfully ($miseExe)."
}

# 3. Ensure mise shims directory is prepended to User PATH (ahead of WindowsApps python stubs)
$miseShims = Join-Path $env:LOCALAPPDATA "mise\shims"
Ensure-UserPathEntry $miseShims -Prepend
Refresh-SessionPath

# 4. Provision Python via mise (no duplicate system Python)
Write-Info "Ensuring Python (latest) is installed and globally active via mise..."
& $miseExe use -g python@latest
if ($LASTEXITCODE -ne 0) {
    Write-ErrMsg "Failed to install Python via mise."
    exit 1
}
& $miseExe reshim | Out-Null
Refresh-SessionPath
Write-Ok "Python is ready via mise."

# 5. Run setup.py using mise-managed Python
$setupScript = Join-Path $PSScriptRoot "setup.py"
if (-not (Test-Path $setupScript)) {
    Write-ErrMsg "setup.py not found at $setupScript"
    exit 1
}

Write-Info "Launching setup.py via mise..."
& $miseExe exec -- python -u $setupScript @args
exit $LASTEXITCODE
