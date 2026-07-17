[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)]
    [ValidateSet('plc_app','robot_app','visual_app')]
    [string]$App
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'Set-DeploymentEnvironment.ps1')
$process = Start-Process -FilePath $script:RuntimePythonw -ArgumentList '-m', $App -WorkingDirectory $script:DeploymentRoot -WindowStyle Normal -PassThru
Start-Sleep -Milliseconds 300
[pscustomobject]@{ app = $App; launcher_pid = $process.Id }
