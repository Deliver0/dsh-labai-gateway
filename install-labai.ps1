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
    只重新探测网关 IP 并更新配置，Key 用上次存的。网关换 IP 后双击 update.bat 就是在跑这个。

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
    # 只给自动化测试用：不拿 Key 去打网关、也不把回环地址换成真实网卡。
    # 正常安装永远不要带这个开关。
    [switch]$SkipKeyCheck,
    [string]$Profile = "desktop",
    [string]$DshHome = (Join-Path $env:USERPROFILE ".dsh")
)

$ErrorActionPreference = "Stop"
# 每次打网关都会弹一下「正在读取 Web 响应」的进度条，把正常输出冲得乱七八糟。
# 这个脚本的输出是给学生看的说明书，不是调试日志，进度条一律不要。
$ProgressPreference = "SilentlyContinue"

# bat 里已经 chcp 65001 了，但 PowerShell 默认还按系统代码页往控制台写，
# 中文会变乱码。显式设成 UTF-8 才能和 65001 对上。
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }

$MARK_BEGIN = "# === labai-gateway BEGIN ==="
$MARK_END   = "# === labai-gateway END ==="
$STATE_DIR  = Join-Path $env:USERPROFILE ".labai"
$STATE_FILE = Join-Path $STATE_DIR "dsh.json"
$LAB_ID     = "lab-ai-gateway-v1"

# 写进配置块的版本号。有了它，重跑脚本才能分清「第一次装」和「升级」——
# 第一次装没必要说"更新了什么"，升级才要说。
$SCRIPT_VERSION = "1.4.6"

# --------------------------------------------------------------------------
# 小工具
# --------------------------------------------------------------------------
function Say($msg, $color = "Gray") { Write-Host $msg -ForegroundColor $color }
function Ok($msg)   { Say "  [OK] $msg" "Green" }
function Warn($msg) { Say "  [!]  $msg" "Yellow" }
function Bad($msg)  { Say "  [X]  $msg" "Red" }

function Read-TextFile($path) {
    # 保留原来的换行风格，避免整文件被重写后 diff 一片红
    if (-not (Test-Path $path)) { return @{ Text = ""; Bom = $false } }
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

# 本机的真实网卡地址（排掉回环、APIPA、WSL/Hyper-V/Docker 这些虚拟网卡）。
# 用来把 127.0.0.1 换成能通过 Key 白名单校验的地址 —— 网关跑在本机时，
# 走 127.0.0.1 连得上，但 Key 的 allowed_ips 里没有 127.0.0.1，
# 结果就是「能连、但一请求就 403 ip_denied」。
function Get-LocalIPv4 {
    $out = New-Object System.Collections.Generic.List[string]
    try {
        Get-NetIPAddress -AddressFamily IPv4 -ErrorAction Stop |
            Where-Object {
                $_.IPAddress -notlike "127.*" -and
                $_.IPAddress -notlike "169.254.*" -and
                $_.InterfaceAlias -notmatch "vEthernet|WSL|Docker|VMware|VirtualBox|Hyper-V|Loopback|Teredo|Bluetooth|Npcap"
            } |
            ForEach-Object { if (-not $out.Contains($_.IPAddress)) { $out.Add($_.IPAddress) } }
    } catch {
        (ipconfig | Select-String "IPv4") | ForEach-Object {
            if ($_ -match "(\d+\.\d+\.\d+\.\d+)") {
                $ip = $matches[1]
                if ($ip -notlike "127.*" -and $ip -notlike "169.254.*" -and -not $out.Contains($ip)) { $out.Add($ip) }
            }
        }
    }
    return $out
}

function Test-IsLoopback([string]$ip) {
    return ($ip -eq "localhost" -or $ip -like "127.*")
}

# 网关地址是回环时换成能过 Key 白名单的本机地址。
# 网关就装在这台机器上时，探测必然先命中 127.0.0.1 —— 连接没问题，
# 但 Key 的 allowed_ips 一般是 10.x 段，一请求就 403。
# 这时把地址换成同机的一块真实网卡（上面也跑着同一个网关）。
function Resolve-GatewayAddress([string]$ip) {
    if ($SkipKeyCheck) { return $ip }
    if (-not (Test-IsLoopback $ip)) { return $ip }
    foreach ($lip in (Get-LocalIPv4)) {
        if (Test-Gateway $lip) {
            Say "  $ip 是本机回环，改用 $lip（Key 白名单只认真实网卡地址）" "Gray"
            return $lip
        }
    }
    return $ip
}

# 用 /v1/models 验一把 Key。返回：
#   ok        200，Key 有效且这个地址在白名单里
#   badkey    401，Key 本身无效
#   ipdenied  403，Key 有效但 allowed_ips 不含这个地址
#   unknown   连不上 / 其它状态码，不做判断
function Test-Key([string]$ip, [string]$key, [int]$port = 8800) {
    if ($SkipKeyCheck) { return "unknown" }
    if (-not $ip -or -not $key) { return "unknown" }
    try {
        $r = Invoke-WebRequest -UseBasicParsing -Uri "http://${ip}:${port}/v1/models" `
            -Headers @{ Authorization = "Bearer $key" } -TimeoutSec 6 -ErrorAction Stop
        if ($r.StatusCode -eq 200) { return "ok" }
        return "unknown"
    } catch {
        $code = $null
        try { $code = [int]$_.Exception.Response.StatusCode } catch { }
        if ($code -eq 401) { return "badkey" }
        if ($code -eq 403) { return "ipdenied" }
        return "unknown"
    }
}

function Find-Gateway([string]$hint) {
    # 1) 显式指定
    if ($hint) {
        Say "  检查指定的网关 $hint ..."
        if (Test-Gateway $hint) { return (Resolve-GatewayAddress $hint) }
        Warn "$hint 上没有网关应答"
    }

    # 2) 上次成功过的地址
    $state = Get-State
    if ($state -and $state.gateway) {
        Say "  试上次的地址 $($state.gateway) ..."
        if (Test-Gateway $state.gateway) { return (Resolve-GatewayAddress $state.gateway) }
        Warn "上次的地址已经不通了，重新找"
    }

    # 3) 校园网常见网段先扫 —— 实验室网关基本都在这儿，先扫能少等十几秒
    $candidates = New-Object System.Collections.Generic.List[string]
    foreach ($net in @("10.16.35", "10.16.34", "10.16.36")) {
        for ($i = 1; $i -le 254; $i++) { $candidates.Add("$net.$i") }
    }

    # 4) 本机所在网段的 /24
    #    必须排掉虚拟网卡：WSL / Hyper-V / Docker / VMware 都挂 172.x 地址，
    #    上面往往还跑着别的东西，扫到就当成网关（实测连到过 172.26.176.1，
    #    那是 WSL 的虚拟网卡，不是实验室的机器）。
    try {
        Get-NetIPAddress -AddressFamily IPv4 -ErrorAction Stop |
            Where-Object {
                $_.IPAddress -notlike "127.*" -and
                $_.IPAddress -notlike "169.254.*" -and
                $_.InterfaceAlias -notmatch "vEthernet|WSL|Docker|VMware|VirtualBox|Hyper-V|Loopback|Teredo|Bluetooth|Npcap"
            } |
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
# 版本: $SCRIPT_VERSION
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
        # baseURL 是本机代理，不含 deepseek.com，pi-ai 的 isDeepSeek 判定为假，
        # thinkingFormat 会落到 openai 分支 -- 那个分支发不出 thinking:{type:disabled}，
        # 结果就是「思考永远关不掉」。显式声明成 deepseek 才走 DeepSeek 专有分支。
        compat:
          thinkingFormat: deepseek
        models:
          - id: deepseek-flash
            name: DeepSeek Flash
            contextWindow: 1000000
            maxTokens: 384000
            # 只有 flash 支持看图。不写 input 的话 DSH 按纯文本处理，粘贴图片会被拦掉。
            input: [text, image]
            # off 必须映射成 null：pi-ai 靠 map.off !== null 判断能不能彻底关思考，
            # 写成别的值它就永远发 enabled。off: null 会从 map 里省略，pi-ai 读到
            # 「缺失」即视为支持，从而发出 thinking:{type:disabled}。
            reasoningEfforts:
              off: null
              low: low
              high: high
              max: max
          - id: deepseek-v4-pro
            name: DeepSeek V4 Pro
            contextWindow: 1000000
            maxTokens: 384000
            # v4-pro 不支持看图，别加 input: image（加了前端放行、上游才 400）。
            reasoningEfforts:
              off: null
              low: low
              high: high
              max: max
$MARK_END
"@
}

# 读一下这台机器现在装的是哪个版本。
# 只用来决定「说什么话」：第一次装就报"装好了"，装过就报"更新完成 旧 → 新"。
# 判断依据有两条，任一条命中就算装过：
#   1. 有本脚本写的 BEGIN 标记块（正常安装 / 升级路径）
#   2. 有 lab436 这个 provider（并入用户自己 llm-pi-ai 段的路径，没有标记块）
function Get-InstalledInfo([string]$path) {
    $none = @{ Installed = $false; Version = $null }
    if (-not (Test-Path $path)) { return $none }
    $text = (Read-TextFile $path).Text
    if ([string]::IsNullOrEmpty($text)) { return $none }

    $hasBlock = $text.Contains($MARK_BEGIN)
    $hasLab = [regex]::IsMatch($text, "(?m)^[ ]+lab436:\s*$")
    if (-not $hasBlock -and -not $hasLab) { return $none }

    $ver = $null
    $m = [regex]::Match($text, "#\s*版本:\s*([0-9]+\.[0-9]+\.[0-9]+)")
    if ($m.Success) { $ver = $m.Groups[1].Value }
    return @{ Installed = $true; Version = $ver }
}

# 从现有 cordis.patch.yml 里把上次写进去的 Key 和网关地址抠出来。
# 老版本脚本不写状态文件（或者写在 %LOCALAPPDATA%\LabAI 那边），只留了配置块。
# 这时 -Repair 会以为「本机没记录」直接退出 —— 可 Key 明明就在配置里躺着。
function Get-ConfigFacts([string]$path) {
    $r = @{ Key = $null; Gateway = $null }
    if (-not (Test-Path $path)) { return $r }
    $text = (Read-TextFile $path).Text
    if ([string]::IsNullOrEmpty($text)) { return $r }

    # 只认 lab436 这一段，别把用户自己配的中转站 Key 抓出来
    $idx = $text.IndexOf("lab436:")
    if ($idx -lt 0) { return $r }
    $seg = $text.Substring($idx, [Math]::Min(4000, $text.Length - $idx))

    # Authorization: "Bearer sk-lab-xxxx"（引号有无都认）
    $mk = [regex]::Match($seg, 'Bearer\s+(sk-lab-[A-Za-z0-9_\-]+)')
    if ($mk.Success) { $r.Key = $mk.Groups[1].Value }

    # baseURL: http://10.16.35.100:8800/v1
    $mg = [regex]::Match($seg, 'baseURL:\s*https?://([0-9]{1,3}(?:\.[0-9]{1,3}){3})')
    if ($mg.Success) { $r.Gateway = $mg.Groups[1].Value }

    return $r
}

# Key 还有第三个去处：DSH 的凭据库。
# 早期走 bin/setup.mjs 那套「插件」安装的机器，Key 是写进 .credentials.yaml 的
# LABAI_API_KEY，cordis.patch.yml 里只有 baseURL、没有 Bearer。
# 这种机器上 -Repair 同样会以为「本机没记录」，所以这里也翻一遍。
function Get-CredentialKey {
    $cands = New-Object System.Collections.Generic.List[string]
    $cands.Add((Join-Path $DshHome ".credentials.yaml"))
    foreach ($h in @(".dsh", ".dsh-desktop")) {
        $p = Join-Path $env:USERPROFILE $h
        $cands.Add((Join-Path $p ".credentials.yaml"))
    }
    foreach ($f in $cands) {
        if (-not (Test-Path $f)) { continue }
        $t = (Read-TextFile $f).Text
        if ([string]::IsNullOrEmpty($t)) { continue }
        $m = [regex]::Match($t, 'LABAI_API_KEY:\s*"?\s*(sk-lab-[A-Za-z0-9_\-]+)')
        if ($m.Success) { return $m.Groups[1].Value }
    }
    return $null
}

function Test-SameVersion($a, $b) {
    if (-not $a -or -not $b) { return $false }
    try { return ([version]$a).Equals([version]$b) } catch { return $false }
}

function Update-Cordis([string]$path, [string]$block, [switch]$Remove) {
    $file = Read-TextFile $path
    $text = $file.Text
    $nl = if ($text -match "`r`n") { "`r`n" } else { "`n" }
    $lines = [System.Collections.Generic.List[string]]::new()
    foreach ($l in ($text -split "?`n")) { $lines.Add($l) }

    # 1) 先摘掉上次写的整段标记块（卸载 / 重装都走这里）
    #    用 while 循环：老版本脚本曾经因为正则被写坏而重复追加过，
    #    磁盘上可能同时存在好几个标记块。一次全清掉才算幂等。
    $had = $false
    # 标记块里夹着的「别人的」条目要先抠出来。最典型的是 DSH 自己写进去的
    # agent-default-model（用户选的默认模型）：它有时会落在我们这段标记块
    # 里面，整块替换时就被一起删掉了 —— 表现就是「重跑一次 update.bat，
    # 默认模型又变回去了」。这里按顶层 "- id: X" 抠出来，写完新块再贴回末尾。
    $keep = New-Object System.Collections.Generic.List[object]
    while ($true) {
        $b = -1; $e = -1
        for ($k = 0; $k -lt $lines.Count; $k++) {
            if ($b -lt 0 -and $lines[$k].Trim() -eq $MARK_BEGIN) { $b = $k; continue }
            if ($b -ge 0 -and $lines[$k].Trim() -eq $MARK_END) { $e = $k; break }
        }
        if ($b -lt 0 -or $e -le $b) { break }
        for ($k = $b + 1; $k -lt $e; $k++) {
            $m = [regex]::Match($lines[$k], "^- id:\s*(\S+)\s*$")
            if (-not $m.Success) { continue }
            $fid = $m.Groups[1].Value
            if ($fid -eq "llm-pi-ai") { continue }
            $stop = $e
            for ($j = $k + 1; $j -lt $e; $j++) {
                if ($lines[$j] -match "^- ") { $stop = $j; break }
            }
            $dup = $false
            foreach ($kb in $keep) { if ($kb[0] -eq $lines[$k]) { $dup = $true; break } }
            if (-not $dup) {
                $blk = @()
                for ($j = $k; $j -lt $stop; $j++) { $blk += $lines[$j] }
                $keep.Add($blk)
            }
            $k = $stop - 1
        }
        $had = $true
        $lines.RemoveRange($b, $e - $b + 1)
        # 收掉留下的连续空行
        for ($k = $lines.Count - 1; $k -ge 1; $k--) {
            if ($lines[$k].Trim().Length -eq 0 -and $lines[$k - 1].Trim().Length -eq 0) { $lines.RemoveAt($k) }
        }
    }

    # 把抠出来的条目贴回文件末尾。文件里已经有同 id 的就不贴，免得重复。
    $appendKept = {
        foreach ($blk in $keep) {
            $fid = ([regex]::Match($blk[0], "^- id:\s*(\S+)\s*$")).Groups[1].Value
            $already = $false
            foreach ($ln in $lines) {
                if ($ln -match ("^- id:\s*" + [regex]::Escape($fid) + "\s*$")) { $already = $true; break }
            }
            if ($already) { continue }
            while ($lines.Count -gt 0 -and $lines[$lines.Count - 1].Trim().Length -eq 0) {
                $lines.RemoveAt($lines.Count - 1)
            }
            if ($lines.Count -gt 0) { $lines.Add("") }
            foreach ($l in $blk) { $lines.Add($l) }
            Say "  已保留你原来的条目：$fid" "Gray"
        }
    }

    if ($Remove) {
        & $appendKept
        Write-TextFile $path ($lines -join $nl) $file.Bom
        return $had
    }

    # 2) 用户自己已经有 llm-pi-ai 段：不能另起一个同 id 的补丁条目
    #    （DSH 会当成两个同名插件），要把 lab436 并进它的 providers 下面。
    $pi = -1
    for ($k = 0; $k -lt $lines.Count; $k++) {
        if ($lines[$k] -match "^- id:\s*llm-pi-ai\s*$") { $pi = $k; break }
    }
    if ($pi -ge 0) {
        # 用户段的作用范围：到下一个顶层 "- " 为止
        $end = $lines.Count
        for ($k = $pi + 1; $k -lt $lines.Count; $k++) {
            if ($lines[$k] -match "^- ") { $end = $k; break }
        }

        # 2a) 我们上次埋进去的 lab436 先整段删掉
        $labIdx = -1; $labIndent = 0
        for ($k = $pi; $k -lt $end; $k++) {
            $m = [regex]::Match($lines[$k], "^(?<ind>[ ]+)lab436:\s*$")
            if ($m.Success) { $labIdx = $k; $labIndent = $m.Groups["ind"].Value.Length; break }
        }
        if ($labIdx -ge 0) {
            $stop = $end
            for ($k = $labIdx + 1; $k -lt $end; $k++) {
                if ($lines[$k].Trim().Length -eq 0) { continue }
                $lead = $lines[$k].Length - $lines[$k].TrimStart(" ").Length
                if ($lead -le $labIndent) { $stop = $k; break }
            }
            $lines.RemoveRange($labIdx, $stop - $labIdx)
            $end = $lines.Count
            for ($k = $pi + 1; $k -lt $lines.Count; $k++) {
                if ($lines[$k] -match "^- ") { $end = $k; break }
            }
            Say "  发现上次装的 lab436，已移除旧版" "Gray"
        }

        # 2b) 找 providers: 那一行
        $provIdx = -1; $provIndent = 0
        for ($k = $pi; $k -lt $end; $k++) {
            $m = [regex]::Match($lines[$k], "^(?<ind>[ ]+)providers:\s*$")
            if ($m.Success) { $provIdx = $k; $provIndent = $m.Groups["ind"].Value.Length; break }
        }
        if ($provIdx -lt 0) {
            throw "你的 cordis.patch.yml 里已经有 llm-pi-ai 段，但它下面没有 providers，脚本不敢自动改。`n" +
                  "请手动把下面这段加进去：`n`n" + $block
        }

        # 2c) 从 block 里抠出 lab436 的子块（去掉标记行与顶层包装）
        #     注意：要按「相对 providers: 的缩进」重排。block 里 lab436 顶格写在
        #     providers 下（相对深度 1，即 2 空格），这里算出自顶格的绝对缩进，
        #     再给每一行补上「相对 providers 的层级」。providers 的子项绝对缩进
        #     是 $provIndent + 2，而 block 里 lab436 自身后面是 2 空格层级，
        #     所以整块要整体右移 ($provIndent) 个空格，而不是 (provIndent + 2)。
        $provPat = '(?ms)^[ ]+lab436:.*?(?=' + [regex]::Escape($MARK_END) + ')'
        $newProv = [regex]::Match($block, $provPat)
        if (-not $newProv.Success) { throw "内部错误：新配置里没有 lab436" }
        $rawLines = @()
        foreach ($sl in (($newProv.Value -replace "`r`n", "`n").TrimEnd() -split "`n")) {
            $rawLines += $sl.TrimEnd()
        }
        # block 里 lab436 行自身的缩进
        $srcIndent = $rawLines[0].Length - $rawLines[0].TrimStart(" ").Length
        # 目标：lab436 行落在 $provIndent + 2
        $delta = ($provIndent + 2) - $srcIndent
        $insert = @()
        foreach ($sl in $rawLines) {
            if ($sl.Trim().Length -eq 0) { $insert += "" }
            elseif ($delta -ge 0) { $insert += (" " * $delta) + $sl }
            else {
                $strip = [Math]::Min(-$delta, $sl.Length - $sl.TrimStart(" ").Length)
                $insert += $sl.Substring($strip)
            }
        }

        # 插在 providers 之后、它现有子项之前
        # 顺手把版本号埋进 lab436 块里（缩进比 lab436 深），下次重跑才知道
        # 是从哪个版本升上来的；2a 的删除逻辑按缩进判断范围，会连它一起清掉，
        # 不会像文件级注释那样越积越多。
        if ($insert.Count -ge 1) {
            $verLine = (" " * ($provIndent + 4)) + "# 版本: $SCRIPT_VERSION"
            $withVer = [System.Collections.Generic.List[string]]::new()
            $withVer.Add($insert[0])
            $withVer.Add($verLine)
            for ($j = 1; $j -lt $insert.Count; $j++) { $withVer.Add($insert[$j]) }
            $insert = $withVer.ToArray()
        }
        $at = $provIdx + 1
        $lines.InsertRange($at, [string[]]$insert)
        & $appendKept
        Write-TextFile $path (($lines -join $nl).TrimEnd() + $nl) $file.Bom
        Say "  已并入你原有的 llm-pi-ai 段" "Green"
        return $true
    }

    # 3) 干净配置：追加一条带标记的独立补丁条目
    $body = ($block -replace "`r?`n", $nl).TrimEnd()
    while ($lines.Count -gt 0 -and $lines[$lines.Count - 1].Trim().Length -eq 0) {
        $lines.RemoveAt($lines.Count - 1)
    }
    if ($lines.Count -gt 0) { $lines.Add("") }
    foreach ($bl in ($body -split "`n")) { $lines.Add($bl) }
    & $appendKept
    Write-TextFile $path (($lines -join $nl) + $nl) $file.Bom
    return $true
}
# 网关的 JSON 是 UTF-8，但响应头没带 charset，Windows PowerShell 5.1 的
# Invoke-RestMethod 会按 latin1 解，中文全变成 å·²ç»…。
# 统一走这个：拿原始字节自己按 UTF-8 解。
function Invoke-GwJson([string]$url, [string]$method = "GET", $bodyBytes = $null, $headers = $null, [int]$timeout = 10) {
    $req = @{
        UseBasicParsing = $true
        Uri             = $url
        Method          = $method
        TimeoutSec      = $timeout
        ErrorAction     = "Stop"
    }
    if ($headers) { $req.Headers = $headers }
    if ($bodyBytes) {
        $req.ContentType = "application/json; charset=utf-8"
        $req.Body = $bodyBytes
    }
    $resp = Invoke-WebRequest @req
    $text = [System.Text.Encoding]::UTF8.GetString($resp.RawContentStream.ToArray())
    try { return ($text | ConvertFrom-Json) } catch { return $null }
}

function Report-Claim([string]$ip, [string]$apiKey, [int]$port = 8800) {
    try {
        $device = "$($env:COMPUTERNAME) / $([System.Environment]::OSVersion.VersionString)"
        $r = Invoke-GwJson "http://${ip}:${port}/gw/api/claim" "POST" `
            ([System.Text.Encoding]::UTF8.GetBytes("{}")) `
            @{ Authorization = "Bearer $apiKey"; "x-labai-device" = $device } 8
        if ($r -and $r.status -eq "pending") {
            Warn "申请已提交，等管理员点「通过」之后重启 DSH 就能用"
        } else {
            $msg = if ($r) { $r.message } else { $null }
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

# 先看一眼这台机器装过没有。
# 装过 → 这次是「更新」，收尾时报"更新完成 旧 → 新"，只列新增的能力；
# 没装过 → 第一次装，收尾报"装好了"，把能力清单当功能介绍念一遍。
$prev = Get-InstalledInfo $cordis
# 并入用户自己 llm-pi-ai 段的写法没有标记块、也就没有版本行，
# 这时退回上次运行记在状态文件里的版本，免得每次都报"更早的版本"。
if ($prev.Installed -and -not $prev.Version) {
    $st = Get-State
    if ($st -and $st.version) { $prev.Version = $st.version }
}
if ($prev.Installed) {
    $wasVer = if ($prev.Version) { "v" + $prev.Version } else { "更早的版本" }
    if (Test-SameVersion $prev.Version $SCRIPT_VERSION) {
        Say "  检测到已经装过 $wasVer，这次只刷新配置（不重复写能力说明）" "Gray"
    } else {
        Say "  检测到已经装过 $wasVer，这次会更新到 v$SCRIPT_VERSION" "Gray"
    }
    Say ""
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

# 网关地址与 Key 的候选来源：状态文件 → 现有配置 → DSH 凭据库。
# 这里只收集候选，真正的取舍放到 [2/3] —— 必须先拿到网关地址，
# 才能用 /v1/models 验一下这把 Key 到底还能不能用。
$state = Get-State
$facts = Get-ConfigFacts $cordis
$credKey = Get-CredentialKey
$keyCands = New-Object System.Collections.Generic.List[string]
$keySrcs  = New-Object System.Collections.Generic.List[string]
if ($Repair -and -not $Key) {
    foreach ($pair in @(
        @{ K = $(if ($state) { $state.key } else { $null }); S = "状态文件" },
        @{ K = $facts.Key;    S = "现有配置" },
        @{ K = $credKey;      S = "DSH 凭据库" }
    )) {
        if ($pair.K -and -not $keyCands.Contains($pair.K)) {
            $keyCands.Add($pair.K)
            $keySrcs.Add($pair.S)
        }
    }
}
if ($Repair) {
    if (-not $Gateway -and $state -and $state.gateway) { $Gateway = $state.gateway }
    if (-not $Gateway -and $facts.Gateway) { $Gateway = $facts.Gateway }
}

Say "[1/3] 找网关"
# 配置里记着的地址先验一遍：通了就不用扫一千多个地址
$hint = $Gateway
if (-not $hint -and $facts.Gateway) { $hint = $facts.Gateway }
$gw = Find-Gateway $hint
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

# -Repair：把候选逐条打到 /v1/models 上验。
# 为什么不能「拿到就用」：状态文件或配置里可能躺着一把早就失效的 Key
# （换过 Key、或者被别的安装脚本写坏），这时照用不误、只会在 DSH 里
# 报「API 密钥无效」，而报错点离真正的原因隔了一整轮。
$ipDenied = $false
# 候选里有没有「网关明确说无效（401）」的。
# 只要有一个，就说明本机留的 Key 已经作废了 —— 这时候不能再弹
# Read-Host 问「直接回车沿用吗」，因为 update.bat 是双击跑的、没人打字，
# 回车等于把废 Key 原样写回去，DSH 里还是「API 密钥无效」。
$keyDead  = $false
if (-not $Key -and $keyCands.Count -gt 0) {
    if ($SkipKeyCheck) {
        # 测试模式：不验，直接用第一个候选
        $Key = $keyCands[0]
        Say "  从$($keySrcs[0])里找到了上次的 Key" "Gray"
    }
    for ($i = 0; -not $SkipKeyCheck -and $i -lt $keyCands.Count; $i++) {
        $cand = $keyCands[$i]
        $src  = $keySrcs[$i]
        $st   = Test-Key $gw $cand
        if ($st -eq "ok") {
            $Key = $cand
            Say "  从${src}里找到了上次的 Key" "Gray"
            break
        }
        if ($st -eq "ipdenied") {
            $ipDenied = $true
            $masked = $cand.Substring(0, [Math]::Min(12, $cand.Length)) + "…"
            Warn "${src}里的 Key（$masked）本身有效，但不允许从 $gw 使用"
        } elseif ($st -eq "badkey") {
            $keyDead = $true
            $masked = $cand.Substring(0, [Math]::Min(12, $cand.Length)) + "…"
            Warn "${src}里的 Key（$masked）已经失效，跳过"
        }
    }
    if (-not $Key -and $ipDenied) {
        Say ""
        Say "  Key 是对的，只是绑定的 IP 不含 $gw。"
        Say "  两个办法：让管理员在管理页把这台机器的 IP 加进去，或者换一把 Key。"
        Say "  临时换地址试：.\install-labai.ps1 -Repair -Gateway <本机 IP>"
        exit 1
    }
}

if (-not $Key -and -not $keyDead) {
    $lastKey = $null
    if ($state -and $state.key) { $lastKey = $state.key }
    elseif ($facts.Key) { $lastKey = $facts.Key }
    elseif ($credKey) { $lastKey = $credKey }
    if ($lastKey) {
        $masked = $lastKey.Substring(0, [Math]::Min(12, $lastKey.Length)) + "…"
        Say "  上次用的 Key：$masked"
        $ans = Read-Host "  直接回车沿用，或粘贴新的 Key"
        if ([string]::IsNullOrWhiteSpace($ans)) { $Key = $lastKey } else { $Key = $ans.Trim() }
    }
}

# 手填 / 参数传入的 Key 也验一遍。这里只警告不中止：
# 显式给的 Key 是刚拿到手的，写不进去反而更麻烦；而状态文件/配置里
# 翻出来的旧 Key（-Repair 那条路）是硬失败，因为还有下一个来源可以试。
if ($Key) {
    $st = Test-Key $gw $Key
    if ($st -eq "badkey") {
        Warn "网关说这把 Key 无效（401）。检查有没有粘全，或者找管理员重新要一把。"
    } elseif ($st -eq "ipdenied") {
        Warn "这把 Key 有效，但不允许从 $gw 使用。"
        Say "        让管理员在管理页把这台机器的 IP 加进去，或者换一把 Key。"
    }
}

if (-not $Key) {
    if ($Repair) {
        if ($keyCands.Count -gt 0) {
            # 找到了，但网关说全都不能用（换过 Key / 被吊销 / 配置被写坏）
            Bad "本机记着的 Key 都失效了，没法直接修。"
            Say "  让管理员在管理页重新发一把 Key，然后重新跑一次安装："
            Say "    .\install-labai.ps1 -Key sk-lab-新Key"
            Say "  或者在 DSH 里重新走一次自助申请（不带 -Repair 跑本脚本）。"
        } else {
            Bad "修复模式要用上次的 Key，但状态文件、现有配置和 DSH 凭据库里都没有。"
            Say "  这台机器还没装过，或者装的时候没留下 Key。"
            Say "  先不带 -Repair 跑一次完整安装（会走自助申请），之后就只需要探测 IP 了。"
        }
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
        $resp = Invoke-GwJson "http://${gw}:8800/gw/api/apply" "POST" `
            ([System.Text.Encoding]::UTF8.GetBytes($payload)) $null 10
    } catch {
        Bad "提交申请失败：$($_.Exception.Message)"
        exit 1
    }
    if (-not $resp -or -not $resp.code) { Bad "网关没返回申请码，稍后再试一次。"; exit 1 }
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
            $st = Invoke-GwJson "http://${gw}:8800/gw/api/apply/$code" "GET" $null $null 8
        } catch { continue }
        if (-not $st) { continue }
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
    version = $SCRIPT_VERSION
    updated = (Get-Date).ToString("s")
})

$sameVer = Test-SameVersion $prev.Version $SCRIPT_VERSION

Say ""
Say "--------------------------------------------------" "Green"
if (-not $prev.Installed) {
    Say "  装好了" "Green"
} elseif ($sameVer) {
    Say "  配置已刷新（v$SCRIPT_VERSION，能力没变）" "Green"
} else {
    $from = if ($prev.Version) { "v" + $prev.Version } else { "旧版" }
    Say "  更新完成  $from → v$SCRIPT_VERSION" "Green"
}
Say "--------------------------------------------------" "Green"
Say ""
Say "  网关      $gw（端口 8800）"
Say "  模型分组  Lab436 → DeepSeek Flash / DeepSeek V4 Pro"
Say "  备份      $backup"
Say ""

# 同版本重跑就别再念一遍功能清单了，用户早就知道了
if (-not ($prev.Installed -and $sameVer)) {
    Say "  这次一并装上的能力：" "White"
    Say "    · 思考档位  模型菜单里能看到 关 / 低 / 高 / 最高，选「关」就不算思考 token"
    Say "    · 看图      切到 DeepSeek Flash 后可以直接粘贴或拖入图片（V4 Pro 不支持）"
    Say ""
}

Say "  下一步：打开 DSH，模型选择里挑「Lab436」，随便发一句话试试。" "White"
Say "  已经开着 DSH 的话，关掉重开一次才会读到新配置。" "White"
Say ""

Report-Claim -ip $gw -apiKey $Key
