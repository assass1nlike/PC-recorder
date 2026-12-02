# 停止本目录的采集器进程（本目录 .venv 里的 pythonw 运行的 run.py）
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
$exe = Join-Path $dir '.venv\Scripts\pythonw.exe'
$procs = Get-CimInstance Win32_Process | Where-Object { $_.Name -eq 'pythonw.exe' -and $_.CommandLine -like ('*' + $exe + '*run.py*') }
if (-not $procs) { Write-Output 'no collector running'; exit 0 }
foreach ($p in $procs) {
    Write-Output ("stopping {0} {1}" -f $p.ProcessId, $p.Name)
    Stop-Process -Id $p.ProcessId -Force
}
