# Launch SBBTracker from source using the local venv.
$env:PYTHONPATH = $PSScriptRoot
& "$PSScriptRoot\venv\Scripts\python.exe" "$PSScriptRoot\sbbtracker\application.py"
