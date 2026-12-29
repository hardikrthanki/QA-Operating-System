$ErrorActionPreference = 'Stop'
$Root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$Core = Join-Path $Root 'services\core'
$Web = Join-Path $Root 'apps\web'
$Gateway = Join-Path $Root 'apps\gateway'
$VenvPython = Join-Path $Core '.venv\Scripts\python.exe'
$Runtime = Join-Path $Root 'runtime_data'
$LogRoot = Join-Path $Runtime 'logs'
$env:QA_OS_RUNTIME_ROOT = $Runtime
$env:PLAYWRIGHT_BROWSERS_PATH = Join-Path $Root '.playwright-browsers'

New-Item -ItemType Directory -Force -Path $Runtime, (Join-Path $Runtime 'projects'), $LogRoot | Out-Null

function Test-PortOpen([int]$Port) {
    return [bool](Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
}

function Start-LoggedProcess([string]$Name, [string]$FilePath, [string[]]$ArgumentList, [string]$WorkingDirectory) {
    $PidFile = Join-Path $LogRoot "$Name.pid"
    if (Test-Path -LiteralPath $PidFile) {
        $ExistingPid = [int](Get-Content -Raw -LiteralPath $PidFile)
        # Only called when the port is closed, so a live process here is stuck.
        if (Get-Process -Id $ExistingPid -ErrorAction SilentlyContinue) {
            & taskkill.exe /PID $ExistingPid /T /F *> $null
        }
    }
    $Process = Start-Process -FilePath $FilePath -ArgumentList $ArgumentList -WorkingDirectory $WorkingDirectory -RedirectStandardOutput (Join-Path $LogRoot "$Name.log") -RedirectStandardError (Join-Path $LogRoot "$Name-error.log") -PassThru -WindowStyle Hidden
    Set-Content -LiteralPath $PidFile -Value $Process.Id
}

if (-not (Test-Path -LiteralPath $VenvPython)) { throw 'Run .\scripts\setup.ps1 first. The core virtual environment is missing.' }
if (-not (Test-Path -LiteralPath (Join-Path $Web 'node_modules'))) { throw 'Run .\scripts\setup.ps1 first. Web packages are missing.' }

if (-not (Test-PortOpen 8001)) {
    Start-LoggedProcess 'core' $VenvPython @('-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', '8001') $Core
}
if (-not (Test-PortOpen 8000)) {
    Start-LoggedProcess 'gateway' $VenvPython @('-m', 'uvicorn', 'app:app', '--host', '127.0.0.1', '--port', '8000') $Gateway
}
if (-not (Test-PortOpen 5173)) {
    $Npm = (Get-Command npm.cmd -ErrorAction SilentlyContinue).Source
    if (-not $Npm) { $Npm = (Get-Command npm).Source }
    Start-LoggedProcess 'web' $Npm @('run', 'dev', '--', '--host', '127.0.0.1', '--port', '5173') $Web
}

$Ready = $false
for ($Attempt = 0; $Attempt -lt 40; $Attempt++) {
    try {
        $Health = Invoke-RestMethod -Uri 'http://127.0.0.1:8000/health' -TimeoutSec 2
        $Page = Invoke-WebRequest -Uri 'http://127.0.0.1:5173/' -UseBasicParsing -TimeoutSec 2
        if ($Health.status -and $Page.Content -match '<title>PIOS</title>') { $Ready = $true; break }
    } catch { Start-Sleep -Milliseconds 500 }
}
if (-not $Ready) { throw 'PIOS did not become ready. Review runtime_data\logs.' }

Write-Host 'PIOS is ready.'
Write-Host 'Dashboard: http://localhost:5173'
Write-Host 'Backend health: http://127.0.0.1:8000/health'
Write-Host "Logs: $LogRoot"
