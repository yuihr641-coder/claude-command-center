# Claude Command Center launcher (PowerShell).
# Usage:  .\start.ps1 [-Project PATH] [-Port 8765] [-Browser]
#   -Browser opens your default browser instead of a frameless Chrome/Edge app window.
param(
    [string]$Project = (Get-Location).Path,
    [int]$Port = 8765,
    [switch]$Browser
)
$server = Join-Path $PSScriptRoot "server.py"
$py = if (Get-Command python -ErrorAction SilentlyContinue) { "python" } elseif (Get-Command py -ErrorAction SilentlyContinue) { "py" } else { $null }
if (-not $py) { Write-Error "Python 3.9+ not found on PATH."; exit 1 }
$mode = if ($Browser) { "--open" } else { "--app" }
$pyArgs = @()
if ($py -eq "py") { $pyArgs += "-3" }
$pyArgs += @($server, "--project", (Resolve-Path $Project).Path, "--port", $Port, $mode)
& $py @pyArgs
