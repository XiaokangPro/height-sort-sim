$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
$python = Join-Path $projectRoot ".venv\Scripts\python.exe"

if (-not (Test-Path -LiteralPath $python)) {
    throw "Project virtual environment not found: $python"
}

Set-Location -LiteralPath $projectRoot
& $python -m compileall -q shared plc_app robot_app visual_app tools tests
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $python -m unittest discover -s tests\unit -p "test_*.py" -v
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $python -m unittest discover -s tests\integration -p "test_*.py" -v
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $python -m visual_app --auto-test --cycles 20
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$previousSmoke = $env:HEIGHT_SORT_UI_SMOKE_MS
try {
    $env:HEIGHT_SORT_UI_SMOKE_MS = "3000"
    & $python -m visual_app
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}
finally {
    if ($null -eq $previousSmoke) {
        Remove-Item Env:HEIGHT_SORT_UI_SMOKE_MS -ErrorAction SilentlyContinue
    }
    else {
        $env:HEIGHT_SORT_UI_SMOKE_MS = $previousSmoke
    }
}
