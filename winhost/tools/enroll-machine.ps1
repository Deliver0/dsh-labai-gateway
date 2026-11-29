<#
实验室 AI · 跳板机一键登记

把一台实验室的 Windows 机器登记成"可信设备"，并在桌面放好快捷方式。
装机时每台机器跑一次，之后学生远程进来直接双击图标就能用。

用法（在跳板机上，PowerShell）：

    powershell -ExecutionPolicy Bypass -File enroll-machine.ps1 `
        -Server http://10.20.30.40:8000 -Code A1B2-C3D4

如果 ds.py 不在脚本旁边，用 -DsPath 指定：

    ... -DsPath D:\lab-ai-gateway\client\ds.py

注意：这个脚本会在本机 %LOCALAPPDATA%\LabAI 下建一个独立的小环境，
不影响机器上已有的 Python，也不往系统目录写东西。
#>

param(
    [Parameter(Mandatory = $true)][string]$Server,
    [Parameter(Mandatory = $true)][string]$Code,
    [string]$DsPath = ""
)

$ErrorActionPreference = 'Stop'

function Step($m) { Write-Host "  $m" }
function Bad($m)  { Write-Host "  [失败] $m" -ForegroundColor Red }

$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$root = Join-Path $env:LOCALAPPDATA 'LabAI'
New-Item -ItemType Directory -Force -Path $root | Out-Null

Write-Host ""
Write-Host "实验室 AI · 跳板机登记"
Write-Host "----------------------------------------"
Step "工作目录  $root"
Step "服务地址  $Server"
Write-Host ""

# ---------------------------------------------------------------- 1. 找 ds.py
if (-not $DsPath) {
    $candidates = @(
        (Join-Path $here 'ds.py'),
        (Join-Path (Split-Path -Parent $here) 'client\ds.py'),
        (Join-Path $here '..\..\client\ds.py')
    )
    foreach ($c in $candidates) {
        if (Test-Path $c) { $DsPath = (Resolve-Path $c).Path; break }
    }
}
if (-not $DsPath -or -not (Test-Path $DsPath)) {
    Bad "找不到 ds.py。请把它放到本脚本旁边，或用 -DsPath 指定路径。"
    exit 1
}
Copy-Item $DsPath (Join-Path $root 'ds.py') -Force
Step "客户端    ds.py 已就位"

# ---------------------------------------------------------------- 2. Python
$py = Get-Command python -ErrorAction SilentlyContinue
if (-not $py) {
    Bad "没有找到 Python。请先安装 python.org 的版本并勾选 Add to PATH。"
    exit 1
}
$ver = & python -c "import sys;print('%d.%d' % sys.version_info[:2])" 2>$null
if (-not $ver) {
    Bad "python 命令不可用（可能是商店占位程序）。请安装 python.org 正式版。"
    exit 1
}
Step "Python    $ver"

# ---------------------------------------------------------------- 3. 独立环境
$vpy = Join-Path $root 'venv\Scripts\python.exe'
if (-not (Test-Path $vpy)) {
    Step "创建环境  venv（首次约 1 分钟）"
    & python -m venv (Join-Path $root 'venv')
}
& $vpy -m pip install --quiet --upgrade pip -i https://pypi.tuna.tsinghua.edu.cn/simple
& $vpy -m pip install --quiet cryptography -i https://pypi.tuna.tsinghua.edu.cn/simple
if ($LASTEXITCODE -ne 0) {
    Bad "依赖安装失败，检查这台机器能不能上外网。"
    exit 1
}
Step "依赖      cryptography OK"

# ---------------------------------------------------------------- 4. 登记
Write-Host ""
Step "开始登记…"
Write-Host ""
Push-Location $root
& $vpy ds.py enroll --server $Server --code $Code
$exit = $LASTEXITCODE
Pop-Location

if ($exit -ne 0) {
    Bad "登记失败，看上面的报错。"
    exit 1
}

# ---------------------------------------------------------------- 5. 快捷方式
$desktop = [Environment]::GetFolderPath('Desktop')
$ws = New-Object -ComObject WScript.Shell

$urlLnk = Join-Path $desktop '实验室 AI.url'
$sc = $ws.CreateShortcut($urlLnk)
$sc.TargetPath = $Server
$sc.Save()
Step "快捷方式  桌面「实验室 AI」"

$batPath = Join-Path $root 'relogin.bat'
$batLines = @(
    '@echo off',
    'chcp 65001 >nul',
    "cd /d `"$root`"",
    "`"$vpy`" ds.py login",
    'if errorlevel 1 pause'
)
[IO.File]::WriteAllLines($batPath, $batLines, (New-Object System.Text.UTF8Encoding($false)))

$batLnk = Join-Path $desktop '实验室 AI（重新登录）.lnk'
$sc2 = $ws.CreateShortcut($batLnk)
$sc2.TargetPath = $batPath
$sc2.WorkingDirectory = $root
$sc2.IconLocation = "$env:SystemRoot\System32\shell32.dll,13"
$sc2.Save()
Step "快捷方式  桌面「实验室 AI（重新登录）」"

Write-Host ""
Write-Host "----------------------------------------"
Write-Host "  登记完成" -ForegroundColor Green
Write-Host ""
Write-Host "  学生远程进来后："
Write-Host "    1. 双击桌面「实验室 AI（重新登录）」，等它自动打开浏览器"
Write-Host "    2. 之后 12 小时内直接双击「实验室 AI」即可"
Write-Host ""
Write-Host "  提示：每台机器只需要跑一次本脚本，邀请码不能重复使用。"
Write-Host ""
