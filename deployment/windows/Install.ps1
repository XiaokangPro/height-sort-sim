[CmdletBinding()]
param(
    [string]$PythonExe = "",
    [switch]$Force
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$Runtime = Join-Path $Root '.runtime'
$Wheelhouse = Join-Path $Root 'wheelhouse'
$LockFile = Join-Path $Root 'requirements.lock'

if (-not $PythonExe) {
    $launcher = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($launcher) {
        $PythonExe = (& $launcher.Source -3.13 -c "import sys; print(sys.executable)").Trim()
    }
    if (-not $PythonExe) {
        $command = Get-Command python.exe -ErrorAction SilentlyContinue
        if ($command) { $PythonExe = $command.Source }
    }
}
if (-not $PythonExe -or -not (Test-Path -LiteralPath $PythonExe)) {
    throw 'CPython 3.13.14 x64 was not found. Install it first or pass -PythonExe.'
}

$probe = & $PythonExe -c "import json,platform,struct,sys; print(json.dumps({'version':platform.python_version(),'bits':struct.calcsize('P')*8,'implementation':platform.python_implementation(),'executable':sys.executable}))"
$pythonInfo = $probe | ConvertFrom-Json
if ($pythonInfo.implementation -ne 'CPython' -or $pythonInfo.version -ne '3.13.14' -or $pythonInfo.bits -ne 64) {
    throw "Required CPython 3.13.14 x64, found $($pythonInfo.implementation) $($pythonInfo.version) $($pythonInfo.bits)-bit"
}

if (Test-Path -LiteralPath $Runtime) {
    if (-not $Force) { throw "$Runtime already exists. Use -Force to rebuild it." }
    $resolvedRoot = [IO.Path]::GetFullPath($Root).TrimEnd('\') + '\'
    $resolvedRuntime = [IO.Path]::GetFullPath($Runtime)
    if (-not $resolvedRuntime.StartsWith($resolvedRoot, [StringComparison]::OrdinalIgnoreCase)) {
        throw "Unsafe runtime path: $resolvedRuntime"
    }
    Remove-Item -LiteralPath $resolvedRuntime -Recurse -Force
}

& $PythonExe -m venv $Runtime
if ($LASTEXITCODE -ne 0) { throw 'Failed to create runtime virtual environment.' }
$RuntimePython = Join-Path $Runtime 'Scripts\python.exe'
& $RuntimePython -m pip install --disable-pip-version-check --no-index --only-binary=:all: --require-hashes --find-links $Wheelhouse -r $LockFile
if ($LASTEXITCODE -ne 0) { throw 'Offline dependency installation failed.' }
& $RuntimePython -m pip check
if ($LASTEXITCODE -ne 0) { throw 'Installed dependency check failed.' }

$deploymentConfig = Join-Path $Root 'config\deployment.ps1'
if (-not (Test-Path -LiteralPath $deploymentConfig)) {
    Copy-Item -LiteralPath (Join-Path $Root 'config\deployment.ps1.example') -Destination $deploymentConfig
}

$checks = [ordered]@{}
foreach ($app in 'plc_app','robot_app','visual_app') {
    & $RuntimePython -m $app --check
    $checks[$app] = $LASTEXITCODE
    if ($LASTEXITCODE -ne 0) { throw "$app startup check failed." }
}
$report = [ordered]@{
    status = 'passed'
    installed_at = (Get-Date).ToUniversalTime().ToString('o')
    python = $pythonInfo
    checks = $checks
}
$report | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath (Join-Path $Root 'install-report.json') -Encoding utf8
Write-Host 'Installation passed. Run Start-All.ps1 or an individual Start-*.ps1 script.'
