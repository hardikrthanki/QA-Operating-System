$ErrorActionPreference = 'Stop'
$Root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$LogRoot = Join-Path $Root 'runtime_data\logs'
foreach ($Name in @('core', 'gateway', 'web', 'backend', 'frontend')) {
    $PidFile = Join-Path $LogRoot "$Name.pid"
    if (-not (Test-Path -LiteralPath $PidFile)) { continue }
    $ProcessIdToStop = [int](Get-Content -Raw -LiteralPath $PidFile)
    $ProcessInfo = Get-CimInstance Win32_Process -Filter "ProcessId = $ProcessIdToStop" -ErrorAction SilentlyContinue
    if ($ProcessInfo -and $ProcessInfo.CommandLine -like "*$Root*") {
        Stop-Process -Id $ProcessIdToStop -ErrorAction SilentlyContinue
        Write-Host "Stopped this project's $Name service."
    }
    Remove-Item -LiteralPath $PidFile -ErrorAction SilentlyContinue
}
