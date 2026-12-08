# Download the card art pinned in scripts\card-art.json, check its SHA-256 (fails on a mismatch) and extract it to cards\.
# Run from anywhere:  .\scripts\fetch-card-art.ps1        (-Force to download again even if cards\ is already there)
param([switch]$Force)
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"  # Invoke-WebRequest is very slow with the progress bar
$root = Split-Path $PSScriptRoot -Parent
Set-Location $root

if ((Test-Path "cards\*.png") -and -not $Force) { Write-Host "cards\ is already there (use -Force to replace it)"; return }

$pin = Get-Content "scripts\card-art.json" -Raw | ConvertFrom-Json
$zip = Join-Path ([IO.Path]::GetTempPath()) "sbbt-card-art.zip"
Write-Host "Downloading $($pin.url)"
Invoke-WebRequest -Uri $pin.url -OutFile $zip -UseBasicParsing

$actual = (Get-FileHash $zip -Algorithm SHA256).Hash.ToLower()
if ($actual -ne $pin.sha256.ToLower()) {
    Remove-Item $zip -ErrorAction SilentlyContinue
    throw "Card art checksum mismatch: expected $($pin.sha256), got $actual"
}

Remove-Item -Recurse -Force "cards" -ErrorAction SilentlyContinue
New-Item -ItemType Directory "cards" | Out-Null
& "$env:SystemRoot\System32\tar.exe" -x -f $zip -C "cards"
if ($LASTEXITCODE -ne 0) { throw "Extracting the card art failed" }
Remove-Item $zip
Write-Host "Card art ready: $((Get-ChildItem cards -Filter *.png).Count) images in cards\"
