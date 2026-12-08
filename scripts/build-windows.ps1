# Build SBBTracker for Windows: PyInstaller app -> staged folder -> installer + portable zip.
# Run from anywhere:  .\scripts\build-windows.ps1
# Needs: requirements + pyinstaller installed (in .\venv if there is one, else the python on PATH, as in CI),
# .\cards (card art: scripts\fetch-card-art.ps1), Inno Setup 6. The version comes from sbbtracker\version.py.
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
Set-Location $root

$version = (Select-String -Path "sbbtracker\version.py" -Pattern '"([^"]+)"').Matches[0].Groups[1].Value
if (-not (Test-Path "cards\*.png")) { throw "cards\ is missing. Run .\scripts\fetch-card-art.ps1 first." }

$iscc = @("$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe", "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "${env:ProgramFiles}\Inno Setup 6\ISCC.exe") |
    Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { $iscc = (Get-Command ISCC.exe -ErrorAction SilentlyContinue).Source }
if (-not $iscc) { throw "Inno Setup 6 not found. Install it: winget install JRSoftware.InnoSetup --scope user" }

Write-Host "Building SBBTracker v$version"
if (Test-Path ".\venv\Scripts\python.exe") { $python = ".\venv\Scripts\python.exe" } else { $python = "python" }
& $python -m PyInstaller --noconfirm --clean SBBTracker.spec
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }

$stage = "dist\release\SBBTracker"
Remove-Item -Recurse -Force "dist\release" -ErrorAction SilentlyContinue
New-Item -ItemType Directory $stage | Out-Null
Copy-Item -Recurse "dist\SBBTracker" "$stage\bin"
Copy-Item -Recurse "assets" "$stage\assets"
Copy-Item -Recurse "cards" "$stage\cards"
Copy-Item "LICENSE" $stage

& $iscc /Q "/DMyAppVersion=$version" "scripts\sbbt.iss"
if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed" }

$zip = "dist\SBBTracker-v$version-portable.zip"
Remove-Item $zip -ErrorAction SilentlyContinue
# bsdtar writes standard forward-slash paths (Compress-Archive on PowerShell 5.1 writes backslashes)
& "$env:SystemRoot\System32\tar.exe" -a -c -f $zip -C "dist\release" SBBTracker
if ($LASTEXITCODE -ne 0) { throw "Zipping failed" }

Get-Item "dist\SBBTracker_installer.exe", $zip | Select-Object Name, @{n = "MB"; e = { [math]::Round($_.Length / 1MB, 1) } }
