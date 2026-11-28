# packaging/make_installer.ps1 — build the Windows installer (Inno Setup).
#
# Locates the Inno Setup compiler (ISCC); if it's absent on a clean windows-latest
# runner, installs Inno Setup 6 via Chocolatey (choco is preinstalled on the runner;
# the direct jrsoftware.org download stopped serving the binary and corrupts it).
# Then compiles packaging\installer.iss -> dist\OwnVoiceReader-Setup-x86_64.exe.
#
# Usage (PowerShell):  pwsh packaging\make_installer.ps1
$ErrorActionPreference = "Stop"

$repo = Split-Path -Parent $PSScriptRoot          # repo root (packaging/ is one level down)
$iss  = Join-Path $PSScriptRoot "installer.iss"
$dist = Join-Path $repo "dist"

# The installer version is the single source of truth in pyproject.toml
# ([project].version); parse it here and pass it to ISCC as a preprocessor define,
# so it is NEVER hardcoded in this script or in installer.iss — a bump in
# pyproject.toml propagates to the built .exe automatically.
$verFile  = Join-Path $repo "pyproject.toml"
$verMatch = Select-String -Path $verFile -Pattern '^\s*version\s*=\s*"([^"]+)"' | Select-Object -First 1
if (-not $verMatch) { throw "could not read project version from $verFile" }
$ver = $verMatch.Matches[0].Groups[1].Value
Write-Host "installer version (from pyproject.toml): $ver"

# 1) Find ISCC: the common install locations, then PATH.
$iscc = $null
$candidates = @(
  "C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
  "C:\Program Files\Inno Setup 6\ISCC.exe",
  "C:\InnoSetup6\ISCC.exe"
)
foreach ($c in $candidates) {
  if (Test-Path $c) { $iscc = $c; break }
}
if (-not $iscc) {
  $cmd = Get-Command iscc -ErrorAction SilentlyContinue
  if ($cmd) { $iscc = $cmd.Source }
}

# 2) Install via Chocolatey if still missing (choco is preinstalled on windows-latest).
if (-not $iscc) {
  Write-Host "ISCC not found; installing Inno Setup 6 via Chocolatey ..."
  choco install innosetup --no-progress -y
  $iscc = "C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
  if (-not (Test-Path $iscc)) {
    throw "Inno Setup installed but ISCC not found at $iscc"
  }
}

Write-Host "Compiling $iss with $iscc (AppVersion=$ver)"
# Capture the FULL ISCC output: its "Compiler engine version: Inno Setup X.Y.Z" line
# identifies the exact ISCC the runner got (the choco-latest 6.7.1 as of 2026-11 rejects
# some optional [Setup] directives, so installer.iss is kept minimal), and on failure the
# full error shows in the logs instead of a bare exit code. The /DAppVersion define feeds
# the version (read from pyproject.toml above) into installer.iss's AppVersion field.
$verDefine = "/DAppVersion=`"$ver`""
$compileLog = & $iscc $verDefine $iss 2>&1
$compileLog | ForEach-Object { Write-Host "  $_" }
if ($LASTEXITCODE -ne 0) {
    throw "Inno Setup failed (exit $LASTEXITCODE); see the log above. An 'Unrecognized [Setup] section directive' means the runner's ISCC is too new for that optional directive — either the .iss is already minimal (drop the directive), or pin a stable ISCC: `choco install innosetup --version=<stable>`."
}

$exe = Join-Path $dist "OwnVoiceReader-Setup-x86_64.exe"
if (-not (Test-Path $exe)) {
  throw "ISCC reported success but $exe was not produced"
}
Write-Host "done: $exe"
