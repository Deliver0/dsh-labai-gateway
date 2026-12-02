# 实验室 AI 助手 · Windows 主机安装脚本
# 用法：右键本文件 -> "使用 PowerShell 运行"（建议以管理员身份）

$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $here

function Info($m) { Write-Host $m -ForegroundColor Cyan }
function Warn($m) { Write-Host $m -ForegroundColor Yellow }
function Bad($m)  { Write-Host $m -ForegroundColor Red }

Write-Host ""
Write-Host "=========================================="
Write-Host "  实验室 AI 助手 · Windows 主机安装"
Write-Host "=========================================="
Write-Host ""

# ---------------------------------------------------------------- 1. 管理员
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) {
    Warn "[提示] 当前不是管理员。防火墙规则和开机自启会跳过，装完后手动补。"
    Write-Host ""
}

# ---------------------------------------------------------------- 2. Python
Info "[1/7] 检查 Python"
$pyCmd = Get-Command python -ErrorAction SilentlyContinue
if (-not $pyCmd) {
    Bad "没有找到 Python。"
    Write-Host "请去 https://www.python.org/downloads/ 下载安装，安装时务必勾选："
    Write-Host "    Add python.exe to PATH"
    Write-Host "装完关掉这个窗口，重新运行本脚本。"
    Read-Host "按回车退出"
    exit 1
}

$pyVer = & python -c "import sys;print('%d.%d' % sys.version_info[:2])" 2>$null
if (-not $pyVer) {
    Bad "python 命令不可用（可能是 Windows 商店的占位程序）。"
    Write-Host "请从 python.org 安装正式版本，并勾选 Add python.exe to PATH。"
    Read-Host "按回车退出"
    exit 1
}
$parts = $pyVer.Split('.')
if ([int]$parts[0] -lt 3 -or ([int]$parts[0] -eq 3 -and [int]$parts[1] -lt 10)) {
    Bad "Python 版本是 $pyVer，需要 3.10 或更高。"
    Read-Host "按回车退出"
    exit 1
}
Write-Host "      Python $pyVer  OK"

# ---------------------------------------------------------------- 3. 虚拟环境
Info "[2/7] 创建运行环境（第一次会下载依赖，约 1-3 分钟）"
$vpy = Join-Path $here ".venv\Scripts\python.exe"
if (-not (Test-Path $vpy)) {
    & python -m venv .venv
}
& $vpy -m pip install --quiet --upgrade pip
# 先试清华镜像，失败则回退官方源
& $vpy -m pip install --quiet -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple 2>$null
if ($LASTEXITCODE -ne 0) {
    Warn "      清华镜像不可用，切换到官方源 ..."
    & $vpy -m pip install --quiet -r requirements.txt
}
if ($LASTEXITCODE -ne 0) {
    Bad "依赖安装失败。检查这台机器能不能上外网。"
    Read-Host "按回车退出"
    exit 1
}
Write-Host "      依赖安装完成"

$pythonw = Join-Path $here ".venv\Scripts\pythonw.exe"
if (-not (Test-Path $pythonw)) { $pythonw = $vpy }

# ---------------------------------------------------------------- 4. 配置
Info "[3/7] 生成配置"

$conf = $null
if (Test-Path "config.json") {
    $conf = Get-Content "config.json" -Raw -Encoding UTF8 | ConvertFrom-Json
    Write-Host "      发现已有 config.json，保留原有密钥"
}

if ($null -eq $conf) {
    $jwt = & $vpy -c "import secrets;print(secrets.token_urlsafe(48))"
    $adm = & $vpy -c "import secrets;print(secrets.token_urlsafe(32))"
    $conf = [PSCustomObject]@{
        port             = 8000
        admin_token      = $adm.Trim()
        jwt_secret       = $jwt.Trim()
        deepseek_api_key = ""
        deepseek_base    = "https://api.deepseek.com"
        models           = @(
            [PSCustomObject]@{ id = "deepseek-flash";   name = "DeepSeek Flash" },
            [PSCustomObject]@{ id = "deepseek-v4-pro";  name = "DeepSeek V4 Pro" }
        )
        default_model    = "deepseek-flash"
        monthly_cost     = 60.0
        monthly_tokens   = 0
        token_ttl_hours  = 12
        cookie_secure    = $false
        invite_ttl_hours = 24
        auto_approve     = $true
        identity_mode    = "device"
        api_enabled      = $true
        api_require_ip   = $true
        # 单价（元/百万 tokens，高峰 / 空闲）。没有这段就算不出钱，额度形同虚设。
        pricing          = [PSCustomObject]@{
            "deepseek-flash" = [PSCustomObject]@{
                cache_hit  = [PSCustomObject]@{ peak = 0.04; offpeak = 0.02 }
                cache_miss = [PSCustomObject]@{ peak = 2.0;  offpeak = 1.0 }
                output     = [PSCustomObject]@{ peak = 8.0;  offpeak = 4.0 }
            }
            "deepseek-v4-pro" = [PSCustomObject]@{
                cache_hit  = [PSCustomObject]@{ peak = 0.30; offpeak = 0.15 }
                cache_miss = [PSCustomObject]@{ peak = 9.0;  offpeak = 4.5 }
                output     = [PSCustomObject]@{ peak = 27.0; offpeak = 13.5 }
            }
        }
        holidays         = @()
        admin_allow_ips  = @("127.0.0.1", "::1")
        trust_proxy      = $false
        balance_watch_minutes = 5
    }
}

if ([string]::IsNullOrWhiteSpace($conf.deepseek_api_key)) {
    Write-Host ""
    Write-Host "  请粘贴 DeepSeek API Key（platform.deepseek.com -> API keys，以 sk- 开头）"
    $sec = Read-Host "  API Key" -AsSecureString
    $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)
    $key = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr)
    [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
    if ([string]::IsNullOrWhiteSpace($key)) {
        Bad "API Key 不能为空。"
        Read-Host "按回车退出"
        exit 1
    }
    $conf.deepseek_api_key = $key.Trim()
}

$port = $conf.port
if (-not $port) { $port = 8000; $conf.port = 8000 }
$json = $conf | ConvertTo-Json -Depth 6
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[IO.File]::WriteAllText((Join-Path $here "config.json"), $json, $utf8NoBom)
Write-Host "      配置已写入 config.json"

# ---------------------------------------------------------------- 5. 连通性
Info "[4/7] 测试 DeepSeek 连通性"
& $vpy check.py
if ($LASTEXITCODE -ne 0) {
    Warn "      连通性测试没通过，先继续，稍后用 check.py 再查。"
}

# ---------------------------------------------------------------- 6. 系统设置
Info "[5/7] 系统设置"
if ($isAdmin) {
    Remove-NetFirewallRule -DisplayName "LabAI" -ErrorAction SilentlyContinue | Out-Null
    New-NetFirewallRule -DisplayName "LabAI" -Direction Inbound -Action Allow `
        -Protocol TCP -LocalPort $port -Profile Private,Domain | Out-Null
    Write-Host "      防火墙已放行 TCP $port（仅专用/域网络）"

    powercfg /change standby-timeout-ac 0 2>$null
    powercfg /change hibernate-timeout-ac 0 2>$null
    powercfg /change disk-timeout-ac 0 2>$null
    Write-Host "      已关闭睡眠/休眠（避免夜里没人用就断线）"
} else {
    Warn "      跳过防火墙和电源设置（需要管理员）"
}

# ---------------------------------------------------------------- 7. 开机自启
Info "[6/7] 开机自启"
if ($isAdmin) {
    try {
        $manage = Join-Path $here "manage.py"
        $act = New-ScheduledTaskAction -Execute $pythonw -Argument ('"' + $manage + '" start')
        $trg = New-ScheduledTaskTrigger -AtLogOn
        Register-ScheduledTask -TaskName "LabAI" -Action $act -Trigger $trg `
            -RunLevel Highest -Force -Description "实验室 AI 助手" | Out-Null
        Write-Host "      已注册计划任务 LabAI（登录后自动启动）"
    } catch {
        Warn "      计划任务注册失败：$($_.Exception.Message)"
        Warn "      可手动运行 start.bat"
    }
} else {
    Warn "      跳过（需要管理员）"
}

# ---------------------------------------------------------------- 8. 启动
Info "[7/7] 启动服务"
$manage = Join-Path $here "manage.py"
Start-Process -FilePath $pythonw -ArgumentList @($manage, "start") -WindowStyle Hidden
Start-Sleep -Seconds 4

$ok = $false
try {
    $r = Invoke-WebRequest -Uri "http://127.0.0.1:$port/healthz" -UseBasicParsing -TimeoutSec 5
    if ($r.StatusCode -eq 200) { $ok = $true }
} catch { }

Write-Host ""
if ($ok) {
    Write-Host "服务已启动" -ForegroundColor Green
} else {
    Warn "服务似乎没起来，试试手动运行 start.bat 看报错"
}

# ---------------------------------------------------------------- 9. 汇总
$ips = @()
try {
    $ips = Get-NetIPAddress -AddressFamily IPv4 |
           Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' } |
           Select-Object -ExpandProperty IPAddress
} catch { }

Write-Host ""
Write-Host "=========================================="
Write-Host "  安装完成"
Write-Host "=========================================="
Write-Host ""
Write-Host "  本机访问    http://127.0.0.1:$port"
foreach ($ip in $ips) {
    Write-Host "  局域网访问  http://${ip}:$port"
}
Write-Host "  API 地址    http://127.0.0.1:$port/v1"
Write-Host ""
Write-Host "  管理员令牌  $($conf.admin_token)"
Write-Host "  配置文件    $here\config.json"
Write-Host "  数据目录    $here\data"
Write-Host ""
Write-Host "下一步："
Write-Host "  1. 双击 admin.bat 打开管理面板（会自动拉起网关并带上令牌）"
Write-Host "  2. 把「发给同学的链接」里的 一键安装.bat 发到群里"
Write-Host "     同学双击、填姓名邮箱，你在 ② 发 Key & 审批 里点「通过」即可"
Write-Host "  3. 同学想自己查用量：管理页 ③ 最下面的「学生查询门户」"
Write-Host "     把那里的 /my 链接发出去，他们用登记邮箱自助注册"
Write-Host ""
Warn "管理员令牌相当于总钥匙，别发到群里。"
Write-Host ""
Read-Host "按回车关闭"
