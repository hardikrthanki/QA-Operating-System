$ErrorActionPreference = 'Stop'
$Root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$Backend = Join-Path $Root 'backend'
$VenvPython = Join-Path $Backend '.venv\Scripts\python.exe'
$Runtime = Join-Path $Root 'runtime_data'
$env:PLAYWRIGHT_BROWSERS_PATH = Join-Path $Root '.playwright-browsers'

Write-Host "Setting up AI QA Platform in: $Root" -ForegroundColor Cyan
if (-not (Get-Command python -ErrorAction SilentlyContinue)) { throw 'Python 3.11 or newer is required.' }
if (-not (Get-Command node -ErrorAction SilentlyContinue)) { throw 'Node.js 20 or newer is required.' }
if (-not (Get-Command npm -ErrorAction SilentlyContinue)) { throw 'npm is required.' }
$PythonVersion = & python -c "import sys; print('.'.join(map(str, sys.version_info[:3])))"
$NodeVersion = & node -p "process.versions.node"
if ([version]$PythonVersion -lt [version]'3.11') { throw "Python 3.11 or newer is required. Found $PythonVersion." }
if ([version]$NodeVersion -lt [version]'20.0') { throw "Node.js 20 or newer is required. Found $NodeVersion." }
if (Get-Command git -ErrorAction SilentlyContinue) { git --version } else { Write-Warning 'Git was not found. Repository branch detection will be unavailable.' }

New-Item -ItemType Directory -Force -Path $Runtime, (Join-Path $Runtime 'projects'), (Join-Path $Runtime 'logs') | Out-Null
if (-not (Test-Path $VenvPython)) {
    python -m venv (Join-Path $Backend '.venv')
}
& $VenvPython -m pip install -r (Join-Path $Backend 'requirements.txt')

Push-Location (Join-Path $Root 'frontend')
try {
    if (Test-Path (Join-Path $Root 'frontend\package-lock.json')) { npm ci } else { npm install }
    npm exec -- playwright install chromium
} finally { Pop-Location }

$env:QA_OS_RUNTIME_ROOT = $Runtime
Push-Location $Backend
try { & $VenvPython -m alembic upgrade head } finally { Pop-Location }

Write-Host ''
Write-Host 'Setup completed.' -ForegroundColor Green
Write-Host 'Start the app with: .\scripts\start.ps1'
