[CmdletBinding()]
param(
    [string]$Output = ""
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'Set-DeploymentEnvironment.ps1')
if (-not $Output) {
    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
    $Output = Join-Path $script:DeploymentRoot "logs\stage6\performance-$stamp"
}
$Output = [IO.Path]::GetFullPath($Output)
New-Item -ItemType Directory -Force -Path $Output | Out-Null

& $script:RuntimePython -m tools.run_stage5_e2e --scenario alternating_20 --simulation-speed 6 --measure-resources --output $Output
if ($LASTEXITCODE -ne 0) { throw '20-cycle performance scenario failed.' }

$previousSmoke = $env:HEIGHT_SORT_UI_SMOKE_MS
$previousMetrics = $env:HEIGHT_SORT_FPS_METRICS_FILE
try {
    $env:HEIGHT_SORT_UI_SMOKE_MS = '10000'
    $env:HEIGHT_SORT_FPS_METRICS_FILE = Join-Path $Output 'visual-fps.json'
    & $script:RuntimePython -m visual_app
    if ($LASTEXITCODE -ne 0) { throw 'Visual FPS measurement failed.' }
}
finally {
    if ($null -eq $previousSmoke) { Remove-Item Env:HEIGHT_SORT_UI_SMOKE_MS -ErrorAction SilentlyContinue } else { $env:HEIGHT_SORT_UI_SMOKE_MS = $previousSmoke }
    if ($null -eq $previousMetrics) { Remove-Item Env:HEIGHT_SORT_FPS_METRICS_FILE -ErrorAction SilentlyContinue } else { $env:HEIGHT_SORT_FPS_METRICS_FILE = $previousMetrics }
}

$stage5 = Get-Content -LiteralPath (Join-Path $Output 'stage5-summary.json') -Raw | ConvertFrom-Json
$fps = Get-Content -LiteralPath (Join-Path $Output 'visual-fps.json') -Raw | ConvertFrom-Json
$scenario = $stage5.reports[0]
$summary = [ordered]@{
    status = if ($scenario.passed) { 'passed' } else { 'failed' }
    cycles = $scenario.result.completed_cycles
    elapsed_s = $scenario.result.elapsed_s
    network_latency_ms = $scenario.analysis.network_latency_ms
    resource_usage = $scenario.resource_usage
    visual_fps = $fps
}
$summary | ConvertTo-Json -Depth 10 | Set-Content -LiteralPath (Join-Path $Output 'performance-summary.json') -Encoding utf8
Write-Host "Performance report: $(Join-Path $Output 'performance-summary.json')"
