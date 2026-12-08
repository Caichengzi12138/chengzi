# Report any Edge/Chrome process that can actually output audio, and list every
# top-level (browser) Edge process so we can tell the user's own window apart.
$all = @(Get-CimInstance Win32_Process | Where-Object { $_.Name -match '^(msedge|chrome|firefox)\.exe$' })

$audio = @($all | Where-Object { $_.CommandLine -and $_.CommandLine -match 'AudioService|audio\.mojom' })
Write-Output ("audio-capable processes: " + $audio.Count)
foreach ($p in $audio) { Write-Output ("  " + $p.Name + " PID=" + $p.ProcessId) }

$browsers = @($all | Where-Object { -not ($_.CommandLine -match '--type=') })
Write-Output ("top-level browser processes: " + $browsers.Count)
foreach ($p in $browsers) {
    $cl = $p.CommandLine
    if ($cl.Length -gt 90) { $cl = $cl.Substring(0, 90) }
    Write-Output ("  " + $p.Name + " PID=" + $p.ProcessId + " CMD=" + $cl)
}
