[CmdletBinding()]
param(
    [double]$SimulationSpeed = 6.0,
    [string]$Output = ""
)

$ErrorActionPreference = 'Stop'
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $ProjectRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $Python)) {
    throw "Python venv not found at $Python. Install requirements.lock first."
}

$Arguments = @(
    '-m', 'tools.run_stage5_e2e',
    '--scenario', 'all',
    '--simulation-speed', "$SimulationSpeed"
)
if ($Output) {
    $Arguments += @('--output', $Output)
}

& $Python @Arguments
exit $LASTEXITCODE
