# 在启动文件夹创建快捷方式，登录后自动运行 start.vbs
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
$lnk = Join-Path ([Environment]::GetFolderPath('Startup')) 'PC-recorder.lnk'
$ws = New-Object -ComObject WScript.Shell
$s = $ws.CreateShortcut($lnk)
$s.TargetPath = 'wscript.exe'
$s.Arguments = '//nologo "' + (Join-Path $dir 'start.vbs') + '"'
$s.WorkingDirectory = $dir
$s.Save()
Write-Output $lnk
