[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$Requirements = Join-Path $ProjectRoot 'requirements.lock'
$AuditRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("height-sort-wheel-" + [guid]::NewGuid())

New-Item -ItemType Directory -Path $AuditRoot | Out-Null
try {
    python -m pip download --require-hashes --only-binary=:all: --dest $AuditRoot -r $Requirements
    if ($LASTEXITCODE -ne 0) { throw "wheel download/hash verification failed" }
    Get-ChildItem -LiteralPath $AuditRoot -Filter '*.whl' |
        Sort-Object Name |
        ForEach-Object {
            $Hash = (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
            [pscustomobject]@{ Name = $_.Name; SHA256 = $Hash }
        } |
        Format-Table -AutoSize
}
finally {
    $ResolvedTemp = [System.IO.Path]::GetFullPath([System.IO.Path]::GetTempPath())
    $ResolvedAudit = [System.IO.Path]::GetFullPath($AuditRoot)
    if ($ResolvedAudit.StartsWith($ResolvedTemp, [System.StringComparison]::OrdinalIgnoreCase)) {
        Remove-Item -LiteralPath $ResolvedAudit -Recurse -Force
    }
}

