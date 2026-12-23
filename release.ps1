<#
.SYNOPSIS
    SoundBridge 一键发版脚本：同步版本号 -> 编译签名 APK -> 打包 PC 端 -> 生成 latest.json -> 可选上传静态服务器。
.DESCRIPTION
    从 release.local.json（或工作区 ../private/soundbridge/release.local.json）读取服务器与域名配置，
    源码仓库本身不保存任何私密 IP、域名或签名密钥。参考 release.example.json。
.EXAMPLE
    .\release.ps1 -BumpPatch -Notes "修复偶发断流"
.EXAMPLE
    .\release.ps1 -Version 0.3.1 -Notes "新功能" -SkipUpload
#>
param(
    [string]$Version = "",
    [switch]$BumpPatch,
    [switch]$BumpMinor,
    [string]$Notes = "",
    [switch]$SkipUpload,
    [string]$ConfigPath = ""
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$PcDir = Join-Path $Root "pc"
$AndroidDir = Join-Path $Root "android"
$InitPy = Join-Path $PcDir "soundbridge\__init__.py"
$GradleFile = Join-Path $AndroidDir "app\build.gradle.kts"
$DistDir = Join-Path $Root "_dist"

# 加载本地私有发布配置（不入库）
$cfgCandidates = @()
if ($ConfigPath) { $cfgCandidates += $ConfigPath }
$cfgCandidates += (Join-Path $Root "release.local.json")
$cfgCandidates += (Join-Path (Split-Path -Parent $Root) "private\soundbridge\release.local.json")
$cfgFile = $cfgCandidates | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
$cfg = if ($cfgFile) { Get-Content -Raw -Encoding UTF8 $cfgFile | ConvertFrom-Json } else { $null }

$BaseUrl = if ($cfg -and $cfg.base_url) { $cfg.base_url.TrimEnd('/') } else { "" }

# 1. 解析当前版本与目标版本
$gradleText = [System.IO.File]::ReadAllText($GradleFile, [System.Text.Encoding]::UTF8)
$curVerMatch = [regex]::Match($gradleText, 'versionName\s*=\s*"([^"]+)"')
$curCodeMatch = [regex]::Match($gradleText, 'versionCode\s*=\s*(\d+)')
if (-not $curVerMatch.Success -or -not $curCodeMatch.Success) {
    throw "无法从 build.gradle.kts 解析当前版本号"
}
$curVer = $curVerMatch.Groups[1].Value
$curCode = [int]$curCodeMatch.Groups[1].Value

if ($Version) {
    if ($Version -notmatch '^\d+\.\d+\.\d+$') {
        throw "版本号格式必须为 x.y.z，例如 0.3.1"
    }
    $targetVer = $Version
    $targetCode = if ($targetVer -eq $curVer) { $curCode } else { $curCode + 1 }
} elseif ($BumpMinor) {
    $parts = $curVer.Split(".")
    $targetVer = "$($parts[0]).$([int]$parts[1] + 1).0"
    $targetCode = $curCode + 1
} elseif ($BumpPatch) {
    $parts = $curVer.Split(".")
    $targetVer = "$($parts[0]).$($parts[1]).$([int]$parts[2] + 1)"
    $targetCode = $curCode + 1
} else {
    $targetVer = $curVer
    $targetCode = $curCode
}

Write-Host "[1/5] 目标版本: v$targetVer (versionCode=$targetCode)" -ForegroundColor Cyan

# 2. 写入双端版本号
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
$initText = [System.IO.File]::ReadAllText($InitPy, [System.Text.Encoding]::UTF8)
$initText = [regex]::Replace($initText, '__version__\s*=\s*"[^"]+"', "__version__ = `"$targetVer`"")
[System.IO.File]::WriteAllText($InitPy, $initText, $utf8NoBom)

$gradleText = [regex]::Replace($gradleText, 'versionCode\s*=\s*\d+', "versionCode = $targetCode")
$gradleText = [regex]::Replace($gradleText, 'versionName\s*=\s*"[^"]+"', "versionName = `"$targetVer`"")
[System.IO.File]::WriteAllText($GradleFile, $gradleText, $utf8NoBom)

# 3. 编译 Android Release APK
Write-Host "[2/5] 编译签名 Android Release APK..." -ForegroundColor Cyan
if ($env:JAVA_HOME -and (Test-Path "$env:JAVA_HOME\bin\java.exe")) {
    $env:PATH = "$env:JAVA_HOME\bin;$env:PATH"
}
if ($BaseUrl) {
    $env:SOUNDBRIDGE_UPDATE_URL = "$BaseUrl/latest.json"
}

Push-Location $AndroidDir
try {
    & .\gradlew.bat assembleRelease
    if ($LASTEXITCODE -ne 0) {
        throw "Gradle assembleRelease 失败 (exit=$LASTEXITCODE)"
    }
} finally {
    Pop-Location
}

$builtApk = Join-Path $AndroidDir "app\build\outputs\apk\release\app-release.apk"
if (-not (Test-Path $builtApk)) {
    throw "未找到构建产物: $builtApk"
}

New-Item -ItemType Directory -Force -Path $DistDir | Out-Null
Get-ChildItem $DistDir -File -ErrorAction SilentlyContinue | Remove-Item -Force
Get-ChildItem $Root -Filter "SoundBridge-*.apk" -File -ErrorAction SilentlyContinue | Remove-Item -Force

$apkName = "SoundBridge-$targetVer.apk"
$rootApk = Join-Path $Root $apkName
$distApk = Join-Path $DistDir $apkName
Copy-Item -Force $builtApk $rootApk
Copy-Item -Force $builtApk $distApk

# 4. 打包 PC 端源码压缩包
Write-Host "[3/5] 打包 PC 端更新包..." -ForegroundColor Cyan
$pcZipName = "SoundBridge-pc-$targetVer.zip"
$distZip = Join-Path $DistDir $pcZipName
$pyCmd = Get-Command python -ErrorAction SilentlyContinue
if (-not $pyCmd) { throw "未在 PATH 中找到 python" }

& $pyCmd.Source -c @"
import json, pathlib, zipfile
pc_dir = pathlib.Path(r'$PcDir')
out_zip = pathlib.Path(r'$distZip')
base_url = r'$BaseUrl'.strip()
with zipfile.ZipFile(out_zip, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
    for p in sorted(pc_dir.rglob('*')):
        if p.is_dir():
            continue
        rel = p.relative_to(pc_dir)
        if any(part in ('__pycache__', 'tests') for part in rel.parts) or p.suffix == '.pyc':
            continue
        if rel.as_posix() == 'soundbridge/update_channel.json':
            continue
        zf.write(p, (pathlib.Path('pc') / rel).as_posix())
    if base_url:
        zf.writestr(
            'pc/soundbridge/update_channel.json',
            json.dumps({'manifest_url': f'{base_url}/latest.json'}, indent=2) + '\n',
        )
print('Packed PC zip:', out_zip.stat().st_size, 'bytes')
"@
if ($LASTEXITCODE -ne 0) { throw "打包 PC 更新包失败" }

# 5. 生成 latest.json（含 SHA-256 校验值）
$apkHash = (Get-FileHash -Algorithm SHA256 $distApk).Hash.ToLower()
$apkSize = (Get-Item $distApk).Length
$zipHash = (Get-FileHash -Algorithm SHA256 $distZip).Hash.ToLower()
$zipSize = (Get-Item $distZip).Length
$releasedAt = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")

$apkUrl = if ($BaseUrl) { "$BaseUrl/$apkName" } else { $apkName }
$zipUrl = if ($BaseUrl) { "$BaseUrl/$pcZipName" } else { $pcZipName }

$manifestObj = [ordered]@{
    version      = $targetVer
    version_code = $targetCode
    released_at  = $releasedAt
    notes        = $Notes
    android      = [ordered]@{
        version      = $targetVer
        version_code = $targetCode
        filename     = $apkName
        url          = $apkUrl
        sha256       = $apkHash
        size         = $apkSize
    }
    pc           = [ordered]@{
        version  = $targetVer
        filename = $pcZipName
        url      = $zipUrl
        sha256   = $zipHash
        size     = $zipSize
    }
}
$manifestJson = $manifestObj | ConvertTo-Json -Depth 5
$distManifest = Join-Path $DistDir "latest.json"
[System.IO.File]::WriteAllText($distManifest, $manifestJson, $utf8NoBom)

Write-Host "[4/5] 本地产物就绪:" -ForegroundColor Green
Write-Host "  APK: $rootApk ($([math]::Round($apkSize / 1MB, 2)) MB, sha256=$($apkHash.Substring(0,12))...)"
Write-Host "  PC : $distZip ($([math]::Round($zipSize / 1KB, 1)) KB, sha256=$($zipHash.Substring(0,12))...)"

if ($SkipUpload) {
    Write-Host "[5/5] 已跳过上传 (-SkipUpload)" -ForegroundColor Yellow
    exit 0
}
if (-not $cfg -or -not $cfg.server_public -or -not $cfg.remote_dir) {
    Write-Host "[5/5] 未检测到 release.local.json，已仅生成本地产物（参考 release.example.json 配置远端上传）。" -ForegroundColor Yellow
    exit 0
}

# 6. 上传到自托管静态目录（支持自动回退备用/内网地址）
$ServerPublic = [string]$cfg.server_public
$ServerWg = [string]$cfg.server_wg
$ServerUser = if ($cfg.server_user) { [string]$cfg.server_user } else { "ubuntu" }
$RemoteDir = [string]$cfg.remote_dir
$SshKey = [string]$cfg.ssh_key
if ($SshKey.StartsWith("~")) {
    $SshKey = Join-Path $env:USERPROFILE $SshKey.Substring(2)
}

Write-Host "[5/5] 上传到静态服务器 ($RemoteDir)..." -ForegroundColor Cyan
$sshTarget = $ServerPublic
$sshCommon = @("-o", "IdentitiesOnly=yes", "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=8")
if ($SshKey -and (Test-Path $SshKey)) {
    $sshCommon = @("-i", $SshKey) + $sshCommon
}

& ssh @sshCommon "$ServerUser@$ServerPublic" "true" 2>$null
if ($LASTEXITCODE -ne 0 -and $ServerWg) {
    Write-Host "  主地址超时，自动切换备用通路 ($ServerWg)..." -ForegroundColor Yellow
    $sshTarget = $ServerWg
    $sshCommon += @("-o", "HostKeyAlias=$ServerPublic")
    & ssh @sshCommon "$ServerUser@$ServerWg" "true"
    if ($LASTEXITCODE -ne 0) { throw "无法连接远端服务器" }
} elseif ($LASTEXITCODE -ne 0) {
    throw "无法连接远端服务器: $ServerPublic"
}

$stageDir = "/home/$ServerUser/.soundbridge-release-stage"
& ssh @sshCommon "$ServerUser@$sshTarget" "rm -rf '$stageDir' && mkdir -p '$stageDir'"
if ($LASTEXITCODE -ne 0) { throw "准备远端暂存目录失败" }

& scp @sshCommon $distApk $distZip $distManifest "${ServerUser}@${sshTarget}:${stageDir}/"
if ($LASTEXITCODE -ne 0) { throw "上传文件失败" }

$remoteCmd = @"
set -e
sudo mkdir -p '$RemoteDir'
sudo rm -f '$RemoteDir'/SoundBridge-*.apk '$RemoteDir'/SoundBridge-pc-*.zip '$RemoteDir'/latest.json
sudo install -m 644 '$stageDir/$apkName' '$RemoteDir/$apkName'
sudo install -m 644 '$stageDir/$pcZipName' '$RemoteDir/$pcZipName'
sudo install -m 644 '$stageDir/latest.json' '$RemoteDir/latest.json'
rm -rf '$stageDir'
ls -lh '$RemoteDir'
"@
& ssh @sshCommon "$ServerUser@$sshTarget" $remoteCmd
if ($LASTEXITCODE -ne 0) { throw "部署到静态目录失败" }

if ($BaseUrl) {
    Write-Host "回读校验 $BaseUrl/latest.json ..." -ForegroundColor Cyan
    try {
        $resp = Invoke-RestMethod -Uri "$BaseUrl/latest.json?t=$(Get-Date -UFormat %s)" -TimeoutSec 10
        if ($resp.version -ne $targetVer) {
            throw "远端版本不匹配: 期望 $targetVer, 实际 $($resp.version)"
        }
        Write-Host "发布成功！线上已生效 v$($resp.version) (code=$($resp.version_code))" -ForegroundColor Green
    } catch {
        Write-Warning "上传已完成，但本机直接回读 HTTPS 失败：$($_.Exception.Message)"
    }
}