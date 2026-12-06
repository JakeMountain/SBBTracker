# Build SBBTracker for Windows: PyInstaller app -> staged folder -> installer + portable zip.
# Run from anywhere:  .\scripts\build-windows.ps1
# Needs: .\venv with requirements + pyinstaller 4.7, .\cards (card art), Inno Setup 6.
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
Set-Location $root

$version = (Select-String -Path "sbbtracker\version.py" -Pattern '"([^"]+)"').Matches[0].Groups[1].Value
if (-not (Test-Path "cards\*.png")) { throw "cards\ is missing. Copy the card art in first (see README)." }

$iscc = @("$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe", "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe") |
    Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { throw "Inno Setup 6 not found. Install it: winget install JRSoftware.InnoSetup --scope user" }

Write-Host "Building SBBTracker v$version"
& .\venv\Scripts\pyinstaller --noconfirm --clean SBBTracker.spec
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }

$stage = "dist\release\SBBTracker"
Remove-Item -Recurse -Force "dist\release" -ErrorAction SilentlyContinue
New-Item -ItemType Directory $stage | Out-Null
Copy-Item -Recurse "dist\SBBTracker" "$stage\bin"
Copy-Item -Recurse "assets" "$stage\assets"
Copy-Item -Recurse "cards" "$stage\cards"
Copy-Item "LICENSE" $stage

& $iscc /Q "scripts\sbbt.iss"
if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed" }

$zip = "dist\SBBTracker-v$version-portable.zip"
Remove-Item $zip -ErrorAction SilentlyContinue
# bsdtar writes standard forward-slash paths (Compress-Archive on PowerShell 5.1 writes backslashes)
& "$env:SystemRoot\System32\tar.exe" -a -c -f $zip -C "dist\release" SBBTracker
if ($LASTEXITCODE -ne 0) { throw "Zipping failed" }

Get-Item "dist\SBBTracker_installer.exe", $zip | Select-Object Name, @{n = "MB"; e = { [math]::Round($_.Length / 1MB, 1) } }
