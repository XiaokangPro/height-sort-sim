[CmdletBinding()]
param(
    [string]$Output = ""
)

$ErrorActionPreference = 'Stop'
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $ProjectRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $Python)) {
    throw "Build environment missing: $Python"
}
$arguments = @('-m','tools.build_release')
if ($Output) { $arguments += @('--output',$Output) }
& $Python @arguments
exit $LASTEXITCODE
