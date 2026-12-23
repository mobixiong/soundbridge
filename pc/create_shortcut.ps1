<#
.SYNOPSIS
    在 Windows 桌面创建无 CMD 黑框的 SoundBridge 快捷方式（带专属图标）。
#>
$ErrorActionPreference = "Stop"
$PcDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$Launcher = Join-Path $PcDir "launcher.pyw"
$Icon = Join-Path $PcDir "soundbridge\assets\soundbridge.ico"

$pywCmd = Get-Command pythonw -ErrorAction SilentlyContinue
if (-not $pywCmd) {
    $pyCmd = Get-Command python -ErrorAction SilentlyContinue
    if ($pyCmd) {
        $cand = Join-Path (Split-Path -Parent $pyCmd.Source) "pythonw.exe"
        if (Test-Path $cand) { $pywPath = $cand }
    }
} else {
    $pywPath = $pywCmd.Source
}
if (-not $pywPath) {
    throw "未找到 pythonw.exe，请先安装 Python 3.10+ 并勾选 Add Python to PATH。"
}

$desktop = [Environment]::GetFolderPath("Desktop")
$lnkPath = Join-Path $desktop "SoundBridge.lnk"

$sh = New-Object -ComObject WScript.Shell
$sc = $sh.CreateShortcut($lnkPath)
$sc.TargetPath = $pywPath
$sc.Arguments = "`"$Launcher`""
$sc.WorkingDirectory = $PcDir
if (Test-Path $Icon) {
    $sc.IconLocation = "$Icon,0"
}
$sc.Description = "SoundBridge — Turn your Android phone into a low-latency PC mic & speaker"
$sc.Save()

Write-Host "已创建桌面快捷方式: $lnkPath" -ForegroundColor Green