$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$pidFile = Join-Path $root 'omni_router.pid'
$logFile = Join-Path $root 'omni_router.log'
$python = 'C:\Users\user\AppData\Local\Programs\Python\Python310\python.exe'
$env:OMNI_HOST = '127.0.0.1'
$env:OMNI_PORT = '8081'
$env:NANO_HOST = '192.168.8.40'
$env:NANO_PORT = '8747'
$env:FALLBACK_HOST = '192.168.8.40'
$env:FALLBACK_PORT = '8780'
$env:ROUTER_HOST = '127.0.0.1'
$env:ROUTER_PORT = '8781'
$action = if ($args.Count -gt 0) { $args[0] } else { 'status' }
function Test-RouterRunning {
    if (Test-Path $pidFile) {
        $processId = Get-Content $pidFile
        return $processId -and (Get-Process -Id $processId -ErrorAction SilentlyContinue)
    }
    return $false
}
switch ($action) {
    'start' {
        if (Test-RouterRunning) { Write-Output "already running: $(Get-Content $pidFile)"; exit 0 }
        $process = Start-Process -FilePath $python -ArgumentList (Join-Path $root 'omni_router.py') -WorkingDirectory $root -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $root 'omni_router_stdout.log') -RedirectStandardError (Join-Path $root 'omni_router_stderr.log')
        Add-Content -Path $logFile -Value "started $($process.Id) $((Get-Date).ToString('o'))"
        Set-Content -Path $pidFile -Value $process.Id
        Start-Sleep -Seconds 2
        if (Test-RouterRunning) { Write-Output "started: $($process.Id)" } else { Write-Error "failed to start; see $logFile"; exit 1 }
    }
    'stop' {
        if (Test-RouterRunning) {
            $processId = Get-Content $pidFile
            Stop-Process -Id $processId -Force -ErrorAction SilentlyContinue
        }
        Remove-Item $pidFile -Force -ErrorAction SilentlyContinue
        Write-Output 'stopped'
    }
    'status' {
        if (Test-RouterRunning) {
            Write-Output "running: $(Get-Content $pidFile)"
            try { (Invoke-WebRequest -Uri 'http://127.0.0.1:8781/health' -TimeoutSec 5 -UseBasicParsing).Content } catch { Write-Error $_.Exception.Message; exit 1 }
        } else { Write-Output 'stopped'; exit 1 }
    }
    default { Write-Error 'usage: omni_router_windows.ps1 {start|stop|status}'; exit 2 }
}
