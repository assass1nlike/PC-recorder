# 列出本目录正在运行的采集器进程
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
$exe = Join-Path $dir '.venv\Scripts\pythonw.exe'
$procs = Get-CimInstance Win32_Process | Where-Object { $_.Name -eq 'pythonw.exe' -and $_.CommandLine -like ('*' + $exe + '*run.py*') }
if (-not $procs) { Write-Output 'no collector running'; exit 0 }
foreach ($p in $procs) { Write-Output ("running {0} {1}" -f $p.ProcessId, $p.Name) }
