[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$VenvPython = Join-Path $ProjectRoot '.venv\Scripts\python.exe'
$Python = if (Test-Path -LiteralPath $VenvPython) { $VenvPython } else { 'python' }

Push-Location $ProjectRoot
try {
    & $Python -m compileall -q shared plc_app robot_app visual_app tests
    if ($LASTEXITCODE -ne 0) { throw "compileall failed with exit code $LASTEXITCODE" }

    & $Python -m unittest discover -s tests\unit -v
    if ($LASTEXITCODE -ne 0) { throw "unit tests failed with exit code $LASTEXITCODE" }

    foreach ($App in 'plc_app', 'robot_app', 'visual_app') {
        & $Python -m $App --check
        if ($LASTEXITCODE -ne 0) { throw "$App check failed with exit code $LASTEXITCODE" }
    }
}
finally {
    Pop-Location
}

