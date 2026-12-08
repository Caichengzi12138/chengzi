# Kill Edge processes tied to the temp profiles this session created
# (edgeprof / edgeprof2 / edgeprof3) plus orphaned children whose parent is gone.
$killed = 0
$all = Get-CimInstance Win32_Process -Filter "Name='msedge.exe'"
foreach ($p in $all) {
    $mine = $false
    if ($p.CommandLine -and $p.CommandLine -match 'edgeprof') { $mine = $true }
    if (-not $mine) {
        $parentAlive = $null -ne (Get-Process -Id $p.ParentProcessId -ErrorAction SilentlyContinue)
        if (-not $parentAlive) { $mine = $true }
    }
    if ($mine) {
        try {
            Stop-Process -Id $p.ProcessId -Force -ErrorAction Stop
            $killed++
            Write-Output ("killed PID " + $p.ProcessId)
        } catch { }
    }
}
Write-Output ("cleaned " + $killed + " processes")

Start-Sleep -Milliseconds 600
$left = @(Get-CimInstance Win32_Process -Filter "Name='msedge.exe'")
Write-Output ("remaining msedge: " + $left.Count)
foreach ($p in $left) {
    $cl = $p.CommandLine
    if ($cl -and $cl.Length -gt 100) { $cl = $cl.Substring(0, 100) }
    Write-Output ("  PID=" + $p.ProcessId + " CMD=" + $cl)
}
