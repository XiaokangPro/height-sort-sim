$ErrorActionPreference = 'Stop'
& (Join-Path $PSScriptRoot 'Start-App.ps1') -App plc_app
