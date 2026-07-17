[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$ProcessFile = Join-Path $Root 'run\processes.json'
if (-not (Test-Path -LiteralPath $ProcessFile)) {
    Write-Host 'No tracked deployment processes are running.'
    exit 0
}
$rows = Get-Content -LiteralPath $ProcessFile -Raw | ConvertFrom-Json
$allProcesses = Get-CimInstance Win32_Process
$resolvedRoot = [IO.Path]::GetFullPath($Root).TrimEnd('\') + '\'
$tracked = New-Object 'System.Collections.Generic.HashSet[int]'
foreach ($row in $rows) { $null = $tracked.Add([int]$row.launcher_pid) }
$changed = $true
while ($changed) {
    $changed = $false
    foreach ($process in $allProcesses) {
        if ($tracked.Contains([int]$process.ParentProcessId) -and -not $tracked.Contains([int]$process.ProcessId)) {
            $null = $tracked.Add([int]$process.ProcessId)
            $changed = $true
        }
    }
}

$candidates = $allProcesses | Where-Object { $tracked.Contains([int]$_.ProcessId) }
foreach ($candidate in $candidates) {
    $executable = [string]$candidate.ExecutablePath
    if (-not $executable.StartsWith($resolvedRoot, [StringComparison]::OrdinalIgnoreCase)) {
        continue
    }
    if ($candidate.CommandLine -and $candidate.CommandLine -notmatch ' -m (plc_app|robot_app|visual_app)(\s|$)') {
        continue
    }
    $process = Get-Process -Id $candidate.ProcessId -ErrorAction SilentlyContinue
    if ($process -and $process.MainWindowHandle -ne 0) { $null = $process.CloseMainWindow() }
}
Start-Sleep -Seconds 2
foreach ($candidate in $candidates) {
    $executable = [string]$candidate.ExecutablePath
    if (-not $executable.StartsWith($resolvedRoot, [StringComparison]::OrdinalIgnoreCase)) {
        continue
    }
    $process = Get-Process -Id $candidate.ProcessId -ErrorAction SilentlyContinue
    if ($process) { Stop-Process -Id $candidate.ProcessId -ErrorAction SilentlyContinue }
}
Remove-Item -LiteralPath $ProcessFile -Force
Write-Host 'Tracked deployment processes stopped.'
