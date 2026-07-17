[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'Set-DeploymentEnvironment.ps1')
$RunDirectory = Join-Path $script:DeploymentRoot 'run'
New-Item -ItemType Directory -Force -Path $RunDirectory | Out-Null
$ProcessFile = Join-Path $RunDirectory 'processes.json'
if (Test-Path -LiteralPath $ProcessFile) {
    throw "A deployment process file already exists: $ProcessFile. Run Stop-All.ps1 first."
}

$rows = @()
try {
    foreach ($app in 'plc_app','robot_app','visual_app') {
        $process = Start-Process -FilePath $script:RuntimePythonw -ArgumentList '-m', $app -WorkingDirectory $script:DeploymentRoot -WindowStyle Normal -PassThru
        $rows += [pscustomobject]@{ app = $app; launcher_pid = $process.Id }
    }
    $rows | ConvertTo-Json | Set-Content -LiteralPath $ProcessFile -Encoding utf8
}
catch {
    foreach ($row in $rows) { Stop-Process -Id $row.launcher_pid -ErrorAction SilentlyContinue }
    throw
}
Write-Host 'Three applications started. Robot IK initialization may take about 7 seconds.'
