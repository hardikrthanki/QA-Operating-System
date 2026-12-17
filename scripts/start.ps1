$ErrorActionPreference = 'Stop'
$Root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$Backend = Join-Path $Root 'backend'
$Frontend = Join-Path $Root 'frontend'
$VenvPython = Join-Path $Backend '.venv\Scripts\python.exe'
$Runtime = Join-Path $Root 'runtime_data'
$LogRoot = Join-Path $Runtime 'logs'
$env:PLAYWRIGHT_BROWSERS_PATH = Join-Path $Root '.playwright-browsers'

if (-not (Test-Path $VenvPython) -or -not (Test-Path (Join-Path $Frontend 'node_modules\vite\bin\vite.js'))) {
    throw 'Dependencies are missing. Run .\scripts\setup.ps1 first.'
}
New-Item -ItemType Directory -Force -Path $LogRoot, (Join-Path $Runtime 'projects') | Out-Null
$env:QA_OS_RUNTIME_ROOT = $Runtime

$ExistingHealth = $null
try { $ExistingHealth = Invoke-RestMethod -Uri 'http://127.0.0.1:8000/health' -TimeoutSec 2 } catch {}
if ($ExistingHealth) {
    if ($ExistingHealth.runtime_root -ne $Runtime) { throw 'Port 8000 is already serving a different local application. Close it first, then retry.' }
} else {
    if (Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue) { throw 'Port 8000 is occupied by another application.' }
    $BackendProcess = Start-Process -FilePath $VenvPython -ArgumentList @('-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', '8000') -WorkingDirectory $Backend -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $LogRoot 'backend.log') -RedirectStandardError (Join-Path $LogRoot 'backend-error.log')
    Set-Content -LiteralPath (Join-Path $LogRoot 'backend.pid') -Value $BackendProcess.Id -NoNewline
}
 $ExistingWeb = $null
try { $ExistingWeb = Invoke-WebRequest -Uri 'http://127.0.0.1:5173/' -TimeoutSec 2 -UseBasicParsing } catch {}
if ($ExistingWeb) {
    if ($ExistingWeb.Content -notmatch '<title>AI QA Platform</title>') { throw 'Port 5173 is already serving a different application.' }
} else {
    if (Get-NetTCPConnection -LocalPort 5173 -State Listen -ErrorAction SilentlyContinue) { throw 'Port 5173 is occupied by another application.' }
    $Node = (Get-Command node).Source
    $ViteScript = Join-Path $Frontend 'node_modules\vite\bin\vite.js'
    $FrontendProcess = Start-Process -FilePath $Node -ArgumentList ('"{0}" --host 127.0.0.1' -f $ViteScript) -WorkingDirectory $Frontend -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $LogRoot 'frontend.log') -RedirectStandardError (Join-Path $LogRoot 'frontend-error.log')
    Set-Content -LiteralPath (Join-Path $LogRoot 'frontend.pid') -Value $FrontendProcess.Id -NoNewline
}

$Ready = $false
for ($Attempt = 0; $Attempt -lt 30; $Attempt++) {
    try {
        $ReadyHealth = Invoke-RestMethod -Uri 'http://127.0.0.1:8000/health' -TimeoutSec 2
        if ($ReadyHealth.runtime_root -ne $Runtime) { throw 'The backend health check points to the wrong data folder.' }
        $ReadyWeb = Invoke-WebRequest -Uri 'http://127.0.0.1:5173/' -TimeoutSec 2 -UseBasicParsing
        if ($ReadyWeb.Content -notmatch '<title>AI QA Platform</title>') { throw 'The dashboard title could not be verified.' }
        $Ready = $true
        break
    } catch { Start-Sleep -Seconds 1 }
}
if (-not $Ready) { throw "The local services did not become ready. Review logs in `"$LogRoot`"." }
Write-Host ''
Write-Host 'AI QA Platform is ready.' -ForegroundColor Green
Write-Host 'Dashboard: http://localhost:5173' -ForegroundColor Cyan
Write-Host 'Backend health: http://127.0.0.1:8000/health'
Write-Host "Logs: `"$LogRoot`""
