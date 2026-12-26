$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$pidFile = Join-Path $root 'omni_server.pid'
$logFile = Join-Path $root 'omni_server.log'
$server = 'C:\Users\user\llamacpp\llama-server.exe'
$action = if ($args.Count -gt 0) { $args[0] } else { 'status' }
function Test-OmniRunning {
    if (Test-Path $pidFile) {
        $processId = Get-Content $pidFile
        return $processId -and (Get-Process -Id $processId -ErrorAction SilentlyContinue)
    }
    return $false
}
switch ($action) {
    'start' {
        if (Test-OmniRunning) { Write-Output "already running: $(Get-Content $pidFile)"; exit 0 }
        $process = Start-Process -FilePath $server -ArgumentList @('-hf','LiquidAI/LFM3-Omni-2B-GGUF:Q4_K_M','--reasoning','off','--temp','0','--host','127.0.0.1','--port','8081') -WorkingDirectory $root -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $root 'omni_server_stdout.log') -RedirectStandardError (Join-Path $root 'omni_server_stderr.log')
        Set-Content -Path $pidFile -Value $process.Id
        Start-Sleep -Seconds 3
        if (Test-OmniRunning) { Write-Output "started: $($process.Id)" } else { Write-Error "failed to start; see $logFile"; exit 1 }
    }
    'stop' {
        if (Test-OmniRunning) {
            $processId = Get-Content $pidFile
            Stop-Process -Id $processId -Force -ErrorAction SilentlyContinue
        }
        Remove-Item $pidFile -Force -ErrorAction SilentlyContinue
        Write-Output 'stopped'
    }
    'status' {
        if (Test-OmniRunning) {
            Write-Output "running: $(Get-Content $pidFile)"
            try { (Invoke-WebRequest -Uri 'http://127.0.0.1:8081/v1/models' -TimeoutSec 5 -UseBasicParsing).StatusCode } catch { Write-Error $_.Exception.Message; exit 1 }
        } else { Write-Output 'stopped'; exit 1 }
    }
    default { Write-Error 'usage: omni_server_windows.ps1 {start|stop|status}'; exit 2 }
}
