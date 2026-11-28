<#
.SYNOPSIS
    实验室 AI 网关 —— 一键接入 DSH（不需要 Node、不装插件）

.DESCRIPTION
    只在 DSH 的 cordis.patch.yml 里写一段 llm-pi-ai 的 provider 配置，
    把「Lab436」这一组模型指向实验室网关。改完重启 DSH 就能在模型选择里看到。

    和旧插件方案的区别：
      旧：复制插件到 ~/.dsh/plugins + 建 junction + 改 package.json + 写凭证库 + 改 cordis
      新：只改 cordis.patch.yml 一个文件

    为什么可以这么简单：llm-pi-ai 的 provider 支持在 headers 里直接带
    Authorization，所以 Key 可以内联写进配置，不用碰凭证库。

.PARAMETER Key
    管理员发的 sk-lab- 开头的 Key。不传就交互式输入。

.PARAMETER Gateway
    网关地址，比如 10.16.35.100。不传就自动探测。

.PARAMETER Repair
    只重新探测网关 IP 并更新配置，Key 用上次存的。网关换 IP 后双击「修复连接」就是在跑这个。

.PARAMETER Uninstall
    删掉本脚本写的那一段配置。

.EXAMPLE
    .\install-labai.ps1
    .\install-labai.ps1 -Key sk-lab-xxxx -Gateway 10.16.35.100
    .\install-labai.ps1 -Repair
#>
[CmdletBinding()]
param(
    [string]$Key,
    [string]$Gateway,
    [string]$Name,
    [string]$Email,
    [switch]$Repair,
    [switch]$Uninstall,
    [switch]$Yes,
    [string]$Profile = "desktop",
    [string]$DshHome = (Join-Path $env:USERPROFILE ".dsh")
)

$ErrorActionPreference = "Stop"

# bat 里已经 chcp 65001 了，但 PowerShell 默认还按系统代码页往控制台写，
# 中文会变乱码。显式设成 UTF-8 才能和 65001 对上。
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }

$MARK_BEGIN = "# === labai-gateway BEGIN ==="
$MARK_END   = "# === labai-gateway END ==="
$STATE_DIR  = Join-Path $env:USERPROFILE ".labai"
$STATE_FILE = Join-Path $STATE_DIR "dsh.json"
$LAB_ID     = "lab-ai-gateway-v1"

# --------------------------------------------------------------------------
# 小工具
# --------------------------------------------------------------------------
function Say($msg, $color = "Gray") { Write-Host $msg -ForegroundColor $color }
function Ok($msg)   { Say "  [OK] $msg" "Green" }
function Warn($msg) { Say "  [!]  $msg" "Yellow" }
function Bad($msg)  { Say "  [X]  $msg" "Red" }

function Read-TextFile($path) {
    # 保留原来的换行风格，避免整文件被重写后 diff 一片红
    $bytes = [System.IO.File]::ReadAllBytes($path)
    $hasBom = $bytes.Length -ge 3 -and $bytes[0] -eq 0xEF -and $bytes[1] -eq 0xBB -and $bytes[2] -eq 0xBF
    $text = [System.Text.Encoding]::UTF8.GetString($bytes)
    if ($hasBom) { $text = $text.Substring(1) }
    return @{ Text = $text; Bom = $hasBom }
}

function Write-TextFile($path, $text, $bom) {
    $enc = New-Object System.Text.UTF8Encoding($bom)
    [System.IO.File]::WriteAllText($path, $text, $enc)
}

function Get-State {
    if (Test-Path $STATE_FILE) {
        try { return Get-Content $STATE_FILE -Raw -Encoding UTF8 | ConvertFrom-Json } catch { }
    }
    return $null
}

function Save-State($obj) {
    if (-not (Test-Path $STATE_DIR)) { New-Item -ItemType Directory -Path $STATE_DIR -Force | Out-Null }
    $obj | ConvertTo-Json -Depth 5 | Set-Content $STATE_FILE -Encoding UTF8
}

# --------------------------------------------------------------------------
# 探测网关：并发 TCP 连 8800，连上的再验 /healthz 的 lab 字段
# --------------------------------------------------------------------------
function Test-Gateway([string]$ip, [int]$port = 8800, [int]$timeoutMs = 600) {
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $iar = $client.BeginConnect($ip, $port, $null, $null)
        if (-not $iar.AsyncWaitHandle.WaitOne($timeoutMs)) { return $false }
        $client.EndConnect($iar)
    } catch { return $false } finally { $client.Close() }

    try {
        $url = "http://${ip}:${port}/healthz"
        $r = Invoke-RestMethod -Uri $url -TimeoutSec 3 -ErrorAction Stop
        return ($r.ok -eq $true -and $r.lab -eq $LAB_ID)
    } catch { return $false }
}

function Find-Gateway([string]$hint) {
    # 1) 显式指定
    if ($hint) {
        Say "  检查指定的网关 $hint ..."
        if (Test-Gateway $hint) { return $hint }
        Warn "$hint 上没有网关应答"
    }

    # 2) 上次成功过的地址
    $state = Get-State
    if ($state -and $state.gateway) {
        Say "  试上次的地址 $($state.gateway) ..."
        if (Test-Gateway $state.gateway) { return $state.gateway }
        Warn "上次的地址已经不通了，重新找"
    }

    # 3) 本机所在网段的 /24
    $candidates = New-Object System.Collections.Generic.List[string]
    try {
        Get-NetIPAddress -AddressFamily IPv4 -ErrorAction Stop |
            Where-Object { $_.IPAddress -notlike "127.*" -and $_.IPAddress -notlike "169.254.*" } |
            ForEach-Object {
                $parts = $_.IPAddress.Split(".")
                $prefix = "$($parts[0]).$($parts[1]).$($parts[2])"
                for ($i = 1; $i -le 254; $i++) { $candidates.Add("$prefix.$i") }
            }
    } catch {
        # 老系统没有 Get-NetIPAddress，退回 ipconfig 解析
        (ipconfig | Select-String "IPv4") | ForEach-Object {
            if ($_ -match "(\d+\.\d+\.\d+)\.(\d+)") {
                for ($i = 1; $i -le 254; $i++) { $candidates.Add("$($matches[1]).$i") }
            }
        }
    }

    # 4) 校园网常见网段兜底
    foreach ($net in @("10.16.35", "10.16.34", "10.16.36")) {
        for ($i = 1; $i -le 254; $i++) { $candidates.Add("$net.$i") }
    }

    $list = $candidates | Select-Object -Unique
    Say "  扫描 $($list.Count) 个地址，大概 15 秒 ..."

    # 分批并发：每批 128 个，用 runspace 池
    $found = $null
    $batchSize = 128
    for ($start = 0; $start -lt $list.Count -and -not $found; $start += $batchSize) {
        $batch = $list[$start..([Math]::Min($start + $batchSize - 1, $list.Count - 1))]
        $jobs = @()
        foreach ($ip in $batch) {
            $jobs += [PSCustomObject]@{ IP = $ip; Client = (New-Object System.Net.Sockets.TcpClient) }
        }
        foreach ($j in $jobs) {
            try { $j.Client.BeginConnect($j.IP, 8800, $null, $null) | Out-Null } catch { }
        }
        Start-Sleep -Milliseconds 700
        foreach ($j in $jobs) {
            try {
                if ($j.Client.Connected) {
                    $j.Client.Close()
                    if (Test-Gateway $j.IP) { $found = $j.IP; break }
                } else { $j.Client.Close() }
            } catch { }
        }
        foreach ($j in $jobs) { try { $j.Client.Close() } catch { } }
        # 不写 Write-Progress：在非交互环境（管道 / 重定向）里它会渲染成一堆乱码
        $pct = [Math]::Min(100, [int](($start + $batchSize) / [Math]::Max(1, $list.Count) * 100))
        if ($pct -lt 100) { Write-Host "`r  扫描中 $pct%" -NoNewline } else { Write-Host "`r  扫描完成    " }
    }
    return $found
}

# --------------------------------------------------------------------------
# 写 cordis.patch.yml
# --------------------------------------------------------------------------
function Build-Block([string]$baseUrl, [string]$apiKey) {
    return @"
$MARK_BEGIN
# 这一段由一键安装脚本生成，别手改；要改就重新跑一次安装脚本。
# 走 DSH 内置的 llm-pi-ai：一个实例能挂多个 provider，各自有 displayName，
# 不注册新路由，所以不会和别的 provider 撞车。
# Key 直接放在 headers 里，省得再往凭证库写一遍（少一个出错的地方）。
- id: llm-pi-ai
  config:
    providers:
      lab436:
        displayName: Lab436
        api: openai-completions
        baseURL: $baseUrl
        headers:
          Authorization: "Bearer $apiKey"
        models:
          - id: deepseek-flash
            name: DeepSeek Flash
            contextWindow: 128000
            maxTokens: 8192
          - id: deepseek-v4-pro
            name: DeepSeek V4 Pro
            contextWindow: 128000
            maxTokens: 8192
$MARK_END
"@
}

function Update-Cordis([string]$path, [string]$block, [switch]$Remove) {
    $file = Read-TextFile $path
    $text = $file.Text
    $nl = if ($text -match "`r`n") { "`r`n" } else { "`n" }

    # 先把上次写的块整段拿掉
    $pattern = [regex]::Escape($MARK_BEGIN) + ".*?" + [regex]::Escape($MARK_END)
    $had = [regex]::IsMatch($text, $pattern, "Singleline")
    if ($had) {
        $text = [regex]::Replace($text, $pattern, "", "Singleline")
        # 顺手收掉留下的连续空行
        $text = [regex]::Replace($text, "(\r?\n){3,}", "$nl$nl")
    }

    if ($Remove) {
        Write-TextFile $path $text $file.Bom
        return $had
    }

    # 已经有别人的 llm-pi-ai 段：不硬插，免得把人家配好的 providers 覆盖掉
    $hasOther = [regex]::IsMatch($text, "(?m)^- id:\s*llm-pi-ai\s*$")
    if ($hasOther) {
        throw "你的 cordis.patch.yml 里已经有一段 llm-pi-ai 配置（可能是你自己配的中转站）。`n" +
              "为了不覆盖它，脚本没有动它。请把下面这段手工加进它的 providers 下面：`n`n" +
              $block
    }

    if ($text.Length -gt 0 -and -not $text.EndsWith($nl)) { $text += $nl }
    $text += $nl + ($block -replace "`r?`n", $nl) + $nl
    Write-TextFile $path $text $file.Bom
    return $true
}

# --------------------------------------------------------------------------
# 报到：告诉网关「我这台机器装好了」
# --------------------------------------------------------------------------
function Report-Claim([string]$ip, [string]$apiKey, [int]$port = 8800) {
    try {
        $device = "$($env:COMPUTERNAME) / $([System.Environment]::OSVersion.VersionString)"
        $body = "{}"
        $r = Invoke-RestMethod -Uri "http://${ip}:${port}/gw/api/claim" -Method Post `
            -Headers @{ Authorization = "Bearer $apiKey"; "x-labai-device" = $device } `
            -ContentType "application/json" -Body $body -TimeoutSec 8 -ErrorAction Stop
        if ($r.status -eq "pending") {
            Warn "申请已提交，等管理员点「通过」之后重启 DSH 就能用"
        } else {
            $msg = $r.message
            if (-not $msg) { $msg = "已通过审批，可以直接用" }
            Ok $msg
        }
    } catch {
        Warn "报到没成功（$($_.Exception.Message)）"
        Say "        不影响使用，只是管理员那边看不到你的申请。连上网后重跑一次即可。"
    }
}

# ==========================================================================
# 主流程
# ==========================================================================
Say ""
Say "==================================================" "Cyan"
Say "  实验室 AI 网关 · DSH 接入" "Cyan"
Say "==================================================" "Cyan"
Say ""

$profileDir = Join-Path (Join-Path $DshHome "profiles") $Profile
$cordis = Join-Path $profileDir "cordis.patch.yml"

if (-not (Test-Path $profileDir)) {
    Bad "找不到 DSH profile：$profileDir"
    Say ""
    Say "  DeepSeek Harness 装了没？或者换个 profile："
    Say "    .\install-labai.ps1 -Profile web"
    Say ""
    exit 1
}
if (-not (Test-Path $cordis)) {
    Bad "找不到 $cordis"
    Say "  先启动一次 DSH，让它生成配置文件，再回来运行这个脚本。"
    exit 1
}

# 卸载
if ($Uninstall) {
    $removed = Update-Cordis -path $cordis -block "" -Remove
    if ($removed) { Ok "已删掉 Lab436 那段配置，重启 DSH 生效" }
    else { Warn "配置里没有本脚本写的内容，什么都没改" }
    exit 0
}

# DSH 在跑的话提醒一下
$running = Get-Process -Name "DeepSeek Harness", "dsh" -ErrorAction SilentlyContinue
if ($running -and -not $Yes) {
    Warn "DSH 正在运行。配置改完必须重启它才会生效。"
    Say "        建议现在先完全退出 DSH（托盘图标右键退出），再继续。"
    Say ""
    $ans = Read-Host "  已经退出了吗？直接回车继续，输入 n 取消"
    if ($ans -eq "n") { exit 0 }
}

# 网关地址
$state = Get-State
if ($Repair -and $state -and $state.key) { $Key = $state.key }
if ($Repair -and $state -and $state.gateway -and -not $Gateway) { $Gateway = $state.gateway }

Say "[1/3] 找网关"
if ($Repair) {
    # 修复模式：不信任上次的地址，强制重扫
    if ($state) { $state.gateway = $null }
}
$gw = Find-Gateway $Gateway
if (-not $gw) {
    Bad "没找到网关。"
    Say ""
    Say "  可能的原因："
    Say "    · 没连校园网（手机热点 / 家里宽带都不行）"
    Say "    · 网关那台机器没开机，或者服务没起"
    Say ""
    Say "  知道地址的话直接指定："
    Say "    .\install-labai.ps1 -Gateway 10.16.35.100"
    exit 1
}
Ok "网关在 $gw"

# Key
Say ""
Say "[2/3] 准备 Key"
if (-not $Key) {
    if ($state -and $state.key) {
        $masked = $state.key.Substring(0, [Math]::Min(12, $state.key.Length)) + "…"
        Say "  上次用的 Key：$masked"
        $ans = Read-Host "  直接回车沿用，或粘贴新的 Key"
        if ([string]::IsNullOrWhiteSpace($ans)) { $Key = $state.key } else { $Key = $ans.Trim() }
    }
}

if (-not $Key) {
    if ($Repair) {
        Bad "修复模式要用上次存的 Key，但本机没有记录。"
        Say "  先正常运行一次安装脚本（不带 -Repair），之后再修复就只需要探测 IP 了。"
        exit 1
    }
    # 没有 Key：自助申请。管理员在管理页点一下「通过」，这边自动拿到。
    Say "  还没有 Key，走自助申请（不用先去要 Key）"
    Say ""
    if (-not $Name) {
        $Name = (Read-Host "  你的姓名").Trim()
    } else { Say "  姓名：$Name" }
    if (-not $Email) {
        $Email = (Read-Host "  你的邮箱（或学号@学校）").Trim()
    } else { Say "  邮箱：$Email" }
    if (-not $Name -or $Email -notmatch "@") { Bad "姓名和邮箱都要填，邮箱里要有 @"; exit 1 }

    $payload = @{ name = $Name; email = $Email; device = "$env:COMPUTERNAME" } | ConvertTo-Json
    try {
        $resp = Invoke-RestMethod -Uri "http://${gw}:8800/gw/api/apply" -Method Post `
            -ContentType "application/json; charset=utf-8" `
            -Body ([System.Text.Encoding]::UTF8.GetBytes($payload)) -TimeoutSec 10 -ErrorAction Stop
    } catch {
        Bad "提交申请失败：$($_.Exception.Message)"
        exit 1
    }
    $code = $resp.code
    Say ""
    Say "  --------------------------------------------------" "Yellow"
    Say "   申请码：$code" "Yellow"
    Say "   把这三个字发给管理员，让他点「通过」：" "Yellow"
    Say "     $code" "White"
    Say "  --------------------------------------------------" "Yellow"
    Say ""
    Say "  提交完就不用管了，这里会自动等（最多 5 分钟）…"
    Say ""

    $Key = $null
    for ($i = 0; $i -lt 100; $i++) {
        Start-Sleep -Seconds 3
        try {
            $st = Invoke-RestMethod -Uri "http://${gw}:8800/gw/api/apply/$code" -TimeoutSec 8 -ErrorAction Stop
        } catch { continue }
        if ($st.status -eq "approved" -and $st.api_key) { $Key = $st.api_key; break }
        if ($st.status -eq "rejected") {
            Bad "管理员拒绝了这条申请：$($st.message)"
            exit 1
        }
        if ($i % 5 -eq 4) { Write-Host "`r  还在等管理员处理…（$([int](($i+1)*3)) 秒）" -NoNewline }
    }
    if (-not $Key) {
        Say ""
        Bad "等了 5 分钟还没批。"
        Say "  你的申请码是 $code，跟管理员说一声；批完再跑一次这个脚本就行（不用重新填）。"
        exit 1
    }
    Say ""
    Ok "已通过，拿到 Key"
}

if (-not $Key) { Bad "没有 Key，退出"; exit 1 }
if ($Key -notmatch "^sk-lab-") { Warn "这个 Key 不是 sk-lab- 开头，确认一下没粘错" }
Ok ("Key " + $Key.Substring(0, [Math]::Min(12, $Key.Length)) + "…")

# 写配置
Say ""
Say "[3/3] 写 DSH 配置"
$baseUrl = "http://${gw}:8800/v1"
$block = Build-Block -baseUrl $baseUrl -apiKey $Key

$backupDir = Join-Path $STATE_DIR "backups"
if (-not (Test-Path $backupDir)) { New-Item -ItemType Directory -Path $backupDir -Force | Out-Null }
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$backup = Join-Path $backupDir "cordis.patch.yml.$stamp"
Copy-Item $cordis $backup
Ok "已备份到 $backup"

try {
    Update-Cordis -path $cordis -block $block | Out-Null
} catch {
    Bad $_.Exception.Message
    exit 1
}
Ok "已写入 $cordis"

Save-State ([PSCustomObject]@{
    gateway = $gw
    key     = $Key
    baseUrl = $baseUrl
    updated = (Get-Date).ToString("s")
})

Say ""
Say "--------------------------------------------------" "Green"
Say "  装好了" "Green"
Say "--------------------------------------------------" "Green"
Say ""
Say "  网关      $gw（端口 8800）"
Say "  模型分组  Lab436 → DeepSeek Flash / DeepSeek V4 Pro"
Say "  备份      $backup"
Say ""
Say "  下一步：打开 DSH，模型选择里挑「Lab436」，随便发一句话试试。" "White"
Say ""

Report-Claim -ip $gw -apiKey $Key
