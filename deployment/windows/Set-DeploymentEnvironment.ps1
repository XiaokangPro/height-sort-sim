$script:DeploymentRoot = Split-Path -Parent $PSScriptRoot
$deploymentConfig = Join-Path $script:DeploymentRoot 'config\deployment.ps1'
if (-not (Test-Path -LiteralPath $deploymentConfig)) {
    throw "Missing deployment configuration: $deploymentConfig. Run Install.ps1 first."
}
. $deploymentConfig

$script:RuntimePython = Join-Path $script:DeploymentRoot '.runtime\Scripts\python.exe'
$script:RuntimePythonw = Join-Path $script:DeploymentRoot '.runtime\Scripts\pythonw.exe'
if (-not (Test-Path -LiteralPath $script:RuntimePython)) {
    throw "Runtime environment is missing. Run Install.ps1 first."
}
