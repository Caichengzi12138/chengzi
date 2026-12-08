# Kill only the headless Edge instances this session started, leaving any
# normal user browser window alone.
$targets = Get-CimInstance Win32_Process -Filter "Name='msedge.exe'" |
    Where-Object { $_.CommandLine -and $_.CommandLine -match '--headless' }

if (-not $targets) {
    Write-Output "没有找到 headless Edge 进程"
} else {
    foreach ($p in $targets) {
        Write-Output ("杀 PID {0}" -f $p.ProcessId)
        try { Stop-Process -Id $p.ProcessId -Force -ErrorAction Stop } catch {
            Write-Output ("  失败: " + $_.Exception.Message)
        }
    }
}

Start-Sleep -Milliseconds 800
$left = Get-CimInstance Win32_Process -Filter "Name='msedge.exe'" |
    Where-Object { $_.CommandLine -and $_.CommandLine -match '--headless' }
Write-Output ("剩余 headless 进程数: " + @($left).Count)
