# Put an "SBBTracker (dev)" shortcut on the desktop that runs the tracker from this checkout's source with its venv:
# the newest code on a double-click, no build or install. It uses your normal tracker data (%APPDATA%\SBBTracker).
# Close an installed SBBTracker first: only one tracker runs at a time, and a second start just brings the first
# to the front.
#   powershell -ExecutionPolicy Bypass -File scripts\make-dev-shortcut.ps1 [-Name "SBBTracker (new odds)"]
# -Name: for a second checkout, so that its shortcut doesn't replace the first one's.
param([string]$Name = "SBBTracker (dev)")
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
$pythonw = Join-Path $root "venv\Scripts\pythonw.exe"
if (-not (Test-Path $pythonw)) { throw "No venv at $root\venv: set it up first (README, Running from source)." }

$desktop = [Environment]::GetFolderPath("Desktop")
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut((Join-Path $desktop "$Name.lnk"))
$shortcut.TargetPath = $pythonw  # (pythonw: no console window)
$shortcut.Arguments = "-m sbbtracker.application"
$shortcut.WorkingDirectory = $root  # -m runs the package from here
$shortcut.IconLocation = (Join-Path $root "assets\sbbt.ico")
$shortcut.Description = "SBBTracker from source ($root)"
$shortcut.Save()
Write-Host "Created: $(Join-Path $desktop "$Name.lnk")"
