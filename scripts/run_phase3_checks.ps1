[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $ProjectRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $Python)) {
    throw "Python venv not found at $Python. Install requirements.lock first."
}

Push-Location $ProjectRoot
try {
    & $Python -m pip check
    if ($LASTEXITCODE -ne 0) { throw "pip check failed" }
    & $Python -m compileall -q shared plc_app robot_app visual_app tools tests
    if ($LASTEXITCODE -ne 0) { throw "compileall failed" }
    & $Python -m unittest discover -s tests\unit -v
    if ($LASTEXITCODE -ne 0) { throw "unit tests failed" }
    & $Python -m unittest discover -s tests\integration -v
    if ($LASTEXITCODE -ne 0) { throw "integration tests failed" }
    & $Python -m robot_app --auto-test --cycles 20
    if ($LASTEXITCODE -ne 0) { throw "robot auto-test failed" }
    foreach ($App in 'plc_app', 'robot_app', 'visual_app') {
        & $Python -m $App --check
        if ($LASTEXITCODE -ne 0) { throw "$App check failed" }
    }
}
finally {
    Pop-Location
}
