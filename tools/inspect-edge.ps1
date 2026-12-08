$all = Get-CimInstance Win32_Process -Filter "Name='msedge.exe'"
foreach ($p in $all) {
    $cl = $p.CommandLine
    if ($cl -and $cl.Length -gt 220) { $cl = $cl.Substring(0, 220) }
    Write-Output ("PID={0} PPID={1}" -f $p.ProcessId, $p.ParentProcessId)
    Write-Output ("  CMD=" + $cl)
    $st = try { (Get-Process -Id $p.ProcessId -ErrorAction Stop).StartTime } catch { $null }
    Write-Output ("  START=" + $st)
    Write-Output ""
}
