[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$Pythonw = Join-Path $ProjectRoot '.venv\Scripts\pythonw.exe'
if (-not (Test-Path -LiteralPath $Pythonw)) {
    throw "Python venv not found at $Pythonw. Install requirements.lock first."
}

foreach ($App in 'plc_app', 'robot_app', 'visual_app') {
    Start-Process -FilePath $Pythonw -ArgumentList '-m', $App -WorkingDirectory $ProjectRoot -WindowStyle Normal
}

Write-Host 'Stage-5 demo started. Wait until all peers show 在线, then press H or L in the 3D window.'
