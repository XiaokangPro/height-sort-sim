[CmdletBinding()]
param(
    [string]$Output = ""
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'Set-DeploymentEnvironment.ps1')
$arguments = @('-m','tools.run_stage5_e2e','--scenario','all','--simulation-speed','6')
if ($Output) { $arguments += @('--output',$Output) }
& $script:RuntimePython @arguments
exit $LASTEXITCODE
