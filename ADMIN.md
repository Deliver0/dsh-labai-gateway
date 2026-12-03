# 管理员备忘

同学只看 `README.md`，这里记维护用的东西。

> **网关代码就在本仓库的 `winhost/` 目录里**（`app.py`、`admin.html`、`admin.bat`…）。
> 克隆后 `cd winhost`，再照下面做。第一次装先跑 `install.bat` 或
> `powershell -ExecutionPolicy Bypass -File .\setup.ps1`，它会建虚拟环境、装依赖、
> 生成带随机令牌的 `config.json`。
>
> 同学**不需要** `winhost/`，他们只要根目录的 `一键安装.bat`。

## 管理面板（平时用这个）

**桌面上的「实验室 AI 网关」图标，双击就开。** 它做三件事：网关没跑就在后台拉起来（无窗口）、
等它应答、用默认浏览器打开带令牌的管理页。关掉浏览器不影响网关。

第一次用要先建快捷方式：

```powershell
cd winhost
.venv\Scripts\python.exe tools\make_shortcut.py
# 想顺便开机自启（计划任务，登录后自动起网关）：
.venv\Scripts\python.exe tools\make_shortcut.py --startup
```

它会在桌面生成 `.lnk`，图标是现画的（`winhost/assets/gateway.ico`，深蓝底三根白柱），
指向 `.venv\Scripts\pythonw.exe` + `winhost/tools/launch.py`。
用 `pythonw` 而不是 `python`：它没有控制台窗口，双击不闪黑框。
`launch.py` 用 `DETACHED_PROCESS` 启动网关，脱离父进程独立存活，关掉启动器也不会把它带走。
出错会弹消息框 + 写 `winhost/logs/launcher.log`（没控制台时不然只能靠猜）。

没有桌面图标时，双击 `winhost/admin.bat` 也能用，只是会闪一个控制台窗口。

界面是 `winhost/admin.html`，挂在网关的 `/admin` 上，纯本地、不依赖外网。

打开就是**用量监控**。页签上方是固定区域，不跟着页签切换：

- **今日每人花费**（最顶部）：所有人花在**同一根条**里，按今天的花费占比分色段，
  名字和金额标在各自色段上方（放不下会自动换行，最多 3 行，再多的靠悬停提示）；
  右上角是今日合计。鼠标停在色块上能看到这个人的金额、占比和调用次数。今天没人用时显示空状态。
- **本月每人花费**：排版完全一样，数据换成 `members[].month`，右上角是本月合计。
  同一个人在这两根条里颜色一致（取色按成员在列表里的位置，和日期无关）。

（原来那三张 KPI 卡片——成员总数 / 今日 tokens / 今日费用——已按需求删掉；
这些数在下面的表格和两张图里都能看到。）

三个页签：

| 页签 | 能做什么 |
| --- | --- |
| ① 用量监控（默认） | 两张图：最近 14 天按成员堆叠的每日用量（tokens）、**本月成员费用占比**环形图（按人民币分，圆心是本组本月估算费用）；表格里每人今日/本月调用与 tokens、**本月费用**，点「明细」看按模型拆分（含费用）、最近 20 次调用、他的 Key |
| ② 发 Key & 审批 | 填姓名/邮箱/IP 一步生成 Key；待审批列表显示谁装好了、报到时间和来源 IP，点「通过」/「拒绝」 |
| ③ 成员管理 | 停用 / 恢复 / 通过 / 拒绝 / 重发 Key / 吊销 Key；**每人每月可花的金额**（和可选的每月 tokens 上限），点「改」当场生效，详见下面「额度」；页面底部是**学生查询门户**：谁注册了、谁还没设过密码、一键帮某人设密码、可复制的 `/my` 链接 |

默认每 15 秒自动刷新。令牌来自 `config.json` 的 `admin_token`，bat 会自动带上；手动打开 `/admin` 时页面会让你粘一次。
想直接落在某一页，加 `?tab=keys` 或 `?tab=members`（可以存成书签）。

### 费用是怎么算的

页面上的「¥」是按官方价目表**算**出来的，不是 DeepSeek 给你的账单，但口径和账单一致：

```text
费用 = 缓存命中输入 × 命中价
     + 缓存未命中输入 × 未命中价
     + 输出 × 输出价
     （单位：元 / 百万 tokens，三档各自再分高峰价和空闲价）
```

单价在 `winhost/config.json` 的 `pricing` 里，取自官网定价页：

| 模型 | 输入·缓存命中 | 输入·未命中 | 输出 |
| --- | --- | --- | --- |
| `deepseek-flash` | 0.04 / 0.02 | 2.0 / 1.0 | 8.0 / 4.0 |
| `deepseek-v4-pro` | 0.30 / 0.15 | 9.0 / 4.5 | 27.0 / 13.5 |

两个模型能力不一样，插件里的声明也跟着分开：

| | 看图 | 思考档位 |
| --- | --- | --- |
| `deepseek-flash` | **支持** | 关 / 低 / 高 / 最高 |
| `deepseek-v4-pro` | 不支持 | 关 / 低 / 高 / 最高 |

- **只有 `deepseek-flash` 能看图**。给 v4-pro 加 `input: [text, image]` 会让界面放行图片，
  请求打到上游才报错，所以刻意没加。同学要传图，先在模型选择里切到 Flash。
- **思考是默认开着的**，档位在输入框旁边的模型菜单里选。选「关」上游就真的不算了
  （`reasoning_tokens` 归零），不是省个界面开关。旧版插件没写这几个字段，
  选项里只有两个模型、没有档位；升级后重跑一次安装即可。
- 思考开着的时候，`temperature` / `presence_penalty` / `frequency_penalty` 不生效 ——
  这是上游的行为，不是网关丢参数。

每格是「高峰价 / 空闲价」。**高峰**是北京时间周一至周五 9:00-12:00、14:00-18:00，
其余时间（含整个周末）都算空闲，价格直接打五折。法定节假日官方也按空闲算，
脚本判断不了，可以在 `config.json` 的 `holidays` 里补日期：

```json
"holidays": ["2026-10-01", "2026-10-02"]
```

**缓存命中是大头**。DSH 这类 Agent 工具每次请求都带着同一大段系统提示，
命中缓存的部分只要 1/50 的价。网关从上游 `usage` 里读 `prompt_cache_hit_tokens`
分开记账，所以页面上看到的是真实口径 —— 早期版本没分开记，会高估好几倍。

### 对账（页面上那行「账户对账」）

余额接口不实时：扣完费要过几分钟到十几分钟，`/user/balance` 才变。
所以对账不是「查一次余额」，而是**隔一段时间记一条快照，用区间差值比**：

- 管理页每次刷新，如果距上次快照超过 5 分钟，就自动查一次余额存下来；
- 「刷新余额」按钮强制查一次；
- 差值 = 最早快照余额 − 最新快照余额，和同一时间段的网关记账比。

第一次打开时只有一条快照，会显示「余额快照还不够」，点一次「刷新余额」再来一次就有差值是了。

判断规则：

| 现象 | 意思 |
| --- | --- |
| 差额在 ±0.02 内 | 对上了（余额只精确到分，这点误差正常） |
| 账户扣得比网关多 | 有人拿同一把 Key 绕过网关直连，或者有请求失败了但上游已计费 |
| 网关记得比账户多 | 余额还没入账，等十几分钟再刷 |

想自己跑一次严格校准（发 N 次固定大小的请求、前后查余额、算误差）：

```bash
cd winhost
.venv\Scripts\python.exe tools\calibrate_cost.py -n 20 -c 48000
```

实测过：20 次、每次约 2.7 万 tokens 输入，网关记 ¥0.5553，账户实际扣 ¥0.55。
差 0.005 元，就是余额只显示到分的精度下限。

### 自助申请（同学不用先要 Key）

同学双击安装脚本、填姓名邮箱，管理页 `② 发 Key & 审批` 右边就会出现一条：

```text
王五  wangwu@lab.local  [A1B2-C3D4]        [通过] [拒绝]
提交 2026-11-28 08:49:32 · IP 10.16.35.77 · LAB-PC-07
```

点「通过」会自动做三件事：建成员（直接 active）、签发一把 Key（绑 `/24` 网段）、
把 Key 存进申请记录。**同学那边脚本在轮询，几秒后自动拿到 Key 并写进配置**，
全程不用你手动发。

拒绝就点「拒绝」，可以填原因，同学屏幕上会看到。

> 绑定的是 `/24`（比如 `10.16.35.0/24`）而不是单个 IP：同学换台机器、IP 尾数变了也不用重发，
> 跨网段仍然用不了。要收紧就之后去 `③ 成员管理` 重发一把绑死单 IP 的。

### 学生查询门户（同学自己看花了多少）

`③ 成员管理` 最下面多了一块「学生查询门户」，显示已注册几个人、还没注册的是谁。

同学打开 `http://<网关IP>:8800/my`（那块里有个「复制链接」，直接粘到群里），
用**登记时的邮箱**自助注册一个密码，之后登录就能看到：

- 本月已用 / 剩余 / 百分比，额度每月 1 日 00:00（北京时间）自动清零，页面上带倒计时
- 今天花了多少、本月调用次数和 tokens、按当前速度的月度预测
- 本月每天的柱状图、按模型拆分、最近 12 次调用

**他只能看自己**：接口按 cookie 里的成员 ID 查，看不到别人，也改不了任何东西。

| 情况 | 怎么办 |
| --- | --- |
| 同学忘了密码 | 那一行点「重设密码」，直接敲一个新密码发给他。**不影响他的 Key** |
| 同学说「我注册过了，登录却说没这个账号」 | 看底部「还没设过密码（N 人）」里有没有他 —— 有就是当时没注册成功。点「帮他设密码」当场给一个 |
| 邮箱被抢先注册了 | 找到那一行点「重设密码」覆盖掉，让本人登录后自己改 |
| 想知道谁还没注册 | 底部那张表直接列出姓名 + 邮箱，不用对名字猜 |
| 想彻底关掉某人 | `③` 里点「停用」→ 门户立刻拒绝登录（Key 也同时失效） |

登录页现在会区分三种「进不去」：邮箱不在名单、账号没审批、**还没设过密码**（会自动切到
「首次注册」页签，邮箱留着不用重打）。以前这三种都报「没有这个账号」，看不出该点哪个按钮。

密码存的是 `pbkdf2_sha256`（26 万轮 + 16 字节随机盐），不是明文；连续错 5 次锁 10 分钟。
门户 cookie 的签名密钥从 `jwt_secret` 单独派生，拿它当聊天令牌用不了，反过来也不行。

接口（脚本里想用）：

```bash
curl -c jar.txt -X POST -H "Content-Type: application/json" \
  -d '{"email":"zhangsan@lab.local","password":"..."}' \
  http://127.0.0.1:8800/gw/api/my/login
curl -b jar.txt http://127.0.0.1:8800/gw/api/my/usage
```

管理员侧两个：`GET /gw/api/admin/portal`（已注册列表 + 未注册名单 + 局域网地址）、
`POST /gw/api/admin/portal/reset`（`{"email": "..."}`，清掉密码让本人重注册）。

> 门户地址用的是服务端自己探测的局域网 IP（`lan_ip()`，UDP 选路取网卡地址），
> 不是浏览器里的 `127.0.0.1` —— 管理员本机打开的是回环地址，直接发出去同学打不开。

### 费用是怎么算的（旧版，已作废）

<details>
<summary>早期按「输入 × 2 + 输出 × 8」的算法，留作对照</summary>

那个算法不区分缓存命中、不分峰谷，也不区分模型，会高估 2-5 倍。
现在 `pricing` 里如果只写 `{input, output}` 两个数，代码会自动转成新结构
（`input` 当高峰未命中价，命中价按它的 1%、输出按原值），不至于算出 0。

</details>

### 额度（按花费金额算，可以按人单独调）

网关挡三件事，任一超了就直接拒绝，DSH 里会显示「当前请求的额度已用尽」：

| 限制 | 默认值 | 在哪配 |
| --- | --- | --- |
| **每人每月最多花多少钱** | `monthly_cost`，默认 **¥60.00** | `config.json`（全组默认），也可按人单独设 |
| 每人每月多少 tokens | 默认不限 | 管理页按人设（可选） |
| 全组每月多少 tokens | `monthly_tokens`，默认 **0 = 不限** | `config.json`（想兜底再填数字） |

**给某个人不限额**：管理页 `③` 点他那行「改」，金额填 **`-1`**（填 `0` 也一样），保存后
额度列直接显示「不限」。`-1` 是更直观的写法，填 `-2` 之类的负数会被拒绝。
`config.json` 里的 `monthly_cost` 同理，填 `-1` 就是全组默认不限额。

全组 tokens 兜底默认是关的：一个人把全组额度烧穿，不该连累别人一起停。真要兜底就在
`config.json` 里填个数字（比如 `60000000`）。**注意这是全组共享的一道闸，撞线了所有人都用不了**，
包括没花过钱的人 —— 这就是默认关掉它的原因。

为什么按金额、又为什么按月：条数和真实成本对不上——一次轻量问答可能只花 0.002 元，
一次带长上下文的 Agent 任务可能一次就花 2 元；按条数限，前者被冤枉、后者拦不住。
而按天限又太紧：一天的花费波动很大，月底月初没区别，学生想跑一次长任务就得攒着。
按「每月 60 元」算，正好对上「充一次值、用一个月」的节奏，个人也不用天天算余额。
金额口径和页面上那个「¥」完全一致（同一套 `pricing` 单价、同样按模型分开计价）。

按人调：**管理页 ③ 成员管理 → 「每月额度」那一列点「改」**，弹窗里两项都留空就是恢复默认。
那一格会同时显示「本月已花多少」，超了的人还会标红的「已用满」。
改完立刻生效，不用重启网关，对方也不用重新登录或重发 Key——他下一次请求就能过。

规则很简单：

- **每月金额**：留空 = 跟随 `config.json` 的默认值（那一格标「默认」）；填 `0` = 不限；
  填数字 = 本月累计估算费用到这个数就拦，支持两位小数（比如 `2.5`）。
- **每月 tokens**：留空 = 这个人不限（全组总上限照样管着他）；填数字 = 到了就拦。
- 本月已经超支的人，额度调高后**马上能继续用**，不用等下个月。
- 「本月」按**北京时间自然月**算，每月 1 号 0 点自动清零，不用手工重置。

同样的操作也能走接口（脚本里用）：

```bash
curl -H "X-Admin-Token: $TOKEN" -H "Content-Type: application/json" \
  -d '{"email":"zhangsan@lab.local","monthly_cost":60,"monthly_tokens":null}' \
  http://127.0.0.1:8800/gw/api/admin/members/limit
```

`monthly_cost` / `monthly_tokens` 传 `null` 就是恢复默认。负数会 400，邮箱不存在会 404。

判断顺序在 `app.py` 的 `quota_error()`：先看个人每月金额，再看个人每月 tokens，最后看全组每月 tokens
（全组那道默认关着）。前两个的提示会写「让管理员在管理页把你这条额度调高」，第三个是
「全组本月的总用量已达上限」—— 看到哪一句就知道该调哪个。金额的算法复用 `_usage_block()`，
和表格、图表里的数字同一个来源，不会出现「页面显示花了 19 元但额度说 21 元」这种对不上的情况。

### 对账：账户扣的比网关记的多，钱去哪了

管理页「余额对账」那块给两个数：**账户实扣**（DeepSeek 余额的差值）和**网关记账**（按 usage 表算的）。
差额大不代表记账算错了，先把两件事分开看：

1. **挑一段「有请求记录」的时间，单独比**。如果这段两者差在几分钱以内，说明计价是对的
   （余额只精确到 0.01，加上上游入账延迟，误差本来就有一两毛）。
2. **再看「没有任何请求记录、余额却在掉」的时间段**。这一段扣的钱跟网关无关 ——
   说明有人拿着 `deepseek_api_key` 直接连 `api.deepseek.com`，绕过了网关。
   这种情况网关既看不见、也限不住，**唯一的止损办法是去 DeepSeek 后台换一把新 Key**，
   只填进 `config.json`，不发群、不截图。

常见的绕过来源：同学把 DSH 的 Base URL 填成了官方地址而不是网关地址；某个 IDE 插件里
直接配了官方 Key；旧电脑上还留着一份带真实 Key 的配置。

> 记账本身也有过两个漏点，已经修了：网页聊天（`/gw/api/chat`）在同学中途关页面时，
> 生成器被取消、走不到正常出口，那一笔不记账；`/v1/messages`（Anthropic 格式）没读
> `cache_read_input_tokens`，命中缓存的输入整段不计费。现在前者把记账放在 `finally`，
> 后者把命中/未命中分开记。

### 隔离实验：钱到底是不是同学花的

怀疑有人在绕开网关直连时，全停一遍最快能分清：

```powershell
python tools\members_bulk.py status        # 现在谁在用
python tools\members_bulk.py disable-all   # 先备份状态，再把所有人停用
# 等几个小时，回来看看管理页的余额对账
python tools\members_bulk.py restore       # 按备份原样恢复
```

停用只改 `members.status`，Key、用量、门户账号全都不动，恢复后原样可用。停用期间
同学调接口会拿到 403 `member_disabled`，门户也登不进去。备份文件是
`data/members-status-<时间>.json`，`restore` 默认用最近的一份，也可以指定。

**全停了余额还在掉，那就不是同学花的** —— 是 `deepseek_api_key` 本身在别处被用：
账号主人自己的其他工具、旧电脑上残留的配置、或者 Key 已经泄露出去。这时候换 Key 是
唯一有效的止损，换完只填进 `config.json`，重启网关。

余额快照现在是后台定时记的（`balance_watch_minutes`，默认 10 分钟，填 0 关），
不用一直开着管理页也会有数据 —— 夜里谁在花钱，第二天能看到每分钟级的曲线。

> 额度改过两次口径：早期按「每天 120 条消息」（`members.daily_limit`，单位条），
> 后来按「每天几元」（`members.daily_cost`），现在按「每月几元」（`members.monthly_cost`）。
> 前两列代码里完全不读，第一次加 `monthly_cost` 时会被自动清空。
> 注意**没有做 `×30` 换算**：10 元/天 × 30 天 = 300 元/月，和「每人每月 60」正好相反，
> 所以统一回落到 `config.json` 的默认值，需要例外就在管理页按人改。

## 一名同学从零到能用的完整流程

**现在的流程只有两步**，不用先要 IP、也不用先发 Key：

1. **把安装文件夹（或 GitHub 的 ZIP）发给同学**，让他双击 `一键安装.bat`。
   脚本自己找网关、自己提交申请，屏幕上会给他一个申请码（如 `A1B2-C3D4`）。
2. **你打开管理页 `② 发 Key & 审批`**，右边「自助申请」里能看到他的姓名、邮箱、来源 IP、机器名。
   点「通过」→ 自动建成员 + 发 Key（绑 `/24`）→ 他那边几秒后自动装好。
   他重启 DSH 就能在模型选择里看到 `Lab436`。

他不用报 IP，你也不用私聊发 Key。拒绝就点「拒绝」，可以填原因。

<details>
<summary>老流程（手动发 Key）还留着，需要时能用</summary>

1. **同学报姓名、邮箱、IP**（`ipconfig | findstr /i "IPv4"`，取 `10.16` 开头那个）。
2. **你在管理页 ② 生成 Key**：「允许使用的 IP」填他报的地址（原样粘，不用换算）。
   生成后把 `sk-lab-…` 单独发给本人。此时成员是 `待审批`，Key 还不能用。
3. **他双击 `一键安装.bat`**，脚本问 Key 时直接粘贴（不填姓名邮箱，就不会走自助申请）。
4. **管理页 ② 的「待审批」出现这个人**，核对后点「通过」。
5. 他重新打开 DSH 即可使用。

顺序不能反：先发 Key 再问 IP 的话，他报到时会被 `ip_denied` 挡掉，得重签一次。
</details>

状态：`pending` 待审批 → `active` 正常 → `disabled` 停用/拒绝 → `active` 恢复。
待审批期间所有 API 请求返回 403，但可以先签 Key。停用期间 API、网页登录、签新 Key 都会被拒。

> 兜底：就算同学那步没报到成功，DSH 启动时的 `/v1/models` 也会在网关侧自动登记。

## 发给同学的链接（只发这一个）

```
https://github.com/Deliver0/dsh-labai-gateway/archive/refs/heads/main.zip
```

或者打开 <https://github.com/Deliver0/dsh-labai-gateway> → 绿色 `Code` → `Download ZIP`。
解压后双击里面的 **`一键安装.bat`**。

`raw.githubusercontent.com` 在本校网络不通，jsDelivr 会拦 `.bat`，所以分发只走
`github.com` / Release，别改成 raw 或 CDN 链接。

不过可以只把 `一键安装.bat` 单个文件丢群里 —— 它旁边没有 `install-labai.ps1` 时，
会自己从 `github.com` 拉仓库 ZIP 取出脚本（先写同目录，不行再写 `%LOCALAPPDATA%\LabAI`），
所以微信转发一个 `.bat` 也能装上。README 里也是按这条路写的。

浏览器/Windows 可能提示「此文件不安全」，让同学点「保留 → 仍要运行」即可（未签名的实验室脚本，正常现象）。

## 命令行（不想开界面时）

```powershell
cd <项目目录>\lab-ai-gateway\winhost
$py = ".\.venv\Scripts\python.exe"

& $py ..\gateway\admin_cli.py add 张三 zhangsan@mail.com              # 加人（默认待审批）
& $py ..\gateway\admin_cli.py apikey zhangsan@mail.com 10.16.35.101 张三的工位机  # 发 Key（只显示一次）
& $py ..\gateway\admin_cli.py list                                    # 看所有人
& $py ..\gateway\admin_cli.py usage                                   # 看每人用量
& $py ..\gateway\admin_cli.py usage zhangsan@mail.com                 # 看某个人明细
& $py ..\gateway\admin_cli.py enable zhangsan@mail.com                 # 通过审批 / 恢复
& $py ..\gateway\admin_cli.py disable zhangsan@mail.com 毕业离组        # 停用 / 拒绝
& $py ..\gateway\admin_cli.py keys                                     # 看所有 Key
& $py ..\gateway\admin_cli.py revokekey zhangsan@mail.com              # 吊销 Key（不可恢复，要重发）
```

**停用 vs 吊销**：`disable` 只是把人关掉，原来的 Key 留着，`enable` 后立刻能继续用，适合临时限制。`revokekey` 是把 Key 作废，得重新签发并发给本人，适合 Key 泄露或人真的走了。

`app.py` 和 `config.json` 都是启动时加载的，改完**必须重启网关**才生效；`admin.html` 是每次请求现读的，改完刷新浏览器就行。

## 网关侧要求

`/healthz` 要返回实验室标识，插件靠它认网关，避免连到别人开在 8800 上的服务：

```json
{"ok": true, "ts": "2026-11-05T08:04:20+00:00", "lab": "lab-ai-gateway-v1"}
```

该值要和 `lib/proxy.mjs` 的 `DEFAULTS.labId` 一致。建议换成自己实验室的随机串。

上线前：防火墙放行 TCP 8800（Domain, Private）、网关服务开机自启、确认同学机器上 8801 没被占用。

## 网段与换 IP

默认写在 `lib/proxy.mjs`：

| 配置 | 默认 | 说明 |
| --- | --- | --- |
| `gatewayPort` | `8800` | 网关端口 |
| `listenPort` | `8801` | 同学本机代理端口 |
| `seedIps` | `["10.16.35.100"]` | 已知地址，命中就不扫 |
| `scanNets` | `["10.16.35.0/24", "10.16.32.0/20"]` | 分层扫描网段，按校园网 DHCP 池调整 |
| `probeTimeoutMs` / `concurrency` | `500` / `96` | 探测超时与并发 |

发现顺序：缓存 → seed → 当前 /24 → /20，每跳都校验 `/healthz` 的 `lab`。命中即停，通常几十毫秒。连接中途换 IP 会作废缓存、重新发现、用同一份请求体重试一次。

如果网关换到了扫描范围**之外**的网段，把新 IP 通知大家，让他们各自跑一次（幂等，不会重装）：

```bash
node bin/setup.mjs --seed-ip 10.20.7.31
```

想彻底不扫描，去网络中心做 DHCP 保留 / 固定 IP，写进 `seedIps`。

## 安全边界（开源之后）

源码公开不影响权限 —— 权限靠令牌，不靠代码保密。但公开之后所有人都知道有哪些接口、
参数怎么拼，所以下面这几条要守住。

| 闸 | 现在怎么做 |
| --- | --- |
| 管理接口来源 IP | 默认**只允许网关这台机器自己**（`admin_allow_ips` = `["127.0.0.1","::1"]`，另外自动放行本机网卡地址）。别的机器访问 `/gw/api/admin/*` 直接 403，连令牌都不用试 |
| 管理令牌 | 32 位随机串，`secrets.compare_digest` 常数时间比对；同一 IP 错 10 次锁 10 分钟（本机不计数，免得自己敲错被锁） |
| X-Forwarded-For | 默认**不信任**。uvicorn 以前默认会信，导致局域网里谁都能伪造来源 IP、绕开 API Key 的 IP 绑定；现在 `manage.py` 按 `trust_proxy` 决定，默认 `--no-proxy-headers` |
| 门户密码 | `pbkdf2_sha256`（26 万轮 + 随机盐），错 5 次锁 10 分钟 |
| 门户令牌 | 独立派生密钥 + `scope=portal`，拿去当聊天令牌用不了，反过来也不行 |
| 页面安全头 | `nosniff` / `X-Frame-Options: SAMEORIGIN` / `Referrer-Policy: no-referrer`（防止带 `?token=` 的地址通过 Referer 漏出去） |

### 想在办公室电脑上开管理页

改 `winhost\config.json`，加一行，重启网关：

```json
"admin_allow_ips": ["127.0.0.1", "::1", "10.16.35.7"]
```

支持单 IP 和网段（`10.16.35.0/24`）。**不建议填 `"*"`** —— 那等于把管理接口暴露给整层楼，
令牌一旦被看到（共享屏幕、截图、浏览器历史）就能改额度。

### 真正的风险点，按可能性排

1. **管理页开在别人的机器上**：局域网是明文的，同交换机的人抓包就能看到 `X-Admin-Token`。
   只在网关那台机器上开（桌面快捷方式就是走 `127.0.0.1`）。
2. **`config.json` 被发出去**：里面有 `admin_token` 和 `deepseek_api_key`。
   整包发给别人之前先删掉它 —— `.gitignore` 挡得住 git，挡不住手动压缩。
3. **共享屏幕 / 截图**：管理页地址栏可能还带着 `?token=…`。脚本打开后会立刻
   `history.replaceState` 抹掉，但截图有可能抢在前面。
4. **同学手里的 `sk-lab-…` Key**：只能花额度，改不了任何东西。发现外泄就吊销那一把。

## 本地配置

`~/.labai/dsh.json` 由 `install.bat` 生成，`apiKey` 只存同学本机，不进 GitHub：

```json
{
  "listenPort": 8801,
  "gatewayPort": 8800,
  "labId": "lab-ai-gateway-v1",
  "seedIps": ["10.16.35.100"],
  "scanNets": ["10.16.35.0/24", "10.16.32.0/20"],
  "apiKey": "sk-lab-…",
  "overrideAuth": true
}
```

`overrideAuth: true` 时代理会用本机 Key 覆盖请求的 `Authorization`，所以工具连 Key 都不用填。

## 自检

```bash
node bin/selftest.mjs   # 9 项：模拟网关换 IP，验证发现/重试/POST 重放/误连防护
node bin/smoke.mjs      # 5 项：对真实网关跑模型列表、非流式、SSE、免填 Key
```

```powershell
# 12 项：完整审批链路（发 Key -> 报到 -> 待审批拦截 -> 通过 -> 真实对话 -> 停用/恢复）
# 在 winhost 目录跑，会自动建一个临时测试成员并在结束后清理；会真实消耗一次极小的调用额度
.\.venv\Scripts\python.exe e2e_approval.py
```

```bash
# 改了安装脚本之后跑这个：在临时目录里真跑一遍 bin/setup.mjs，覆盖
# 「全新配置 / 已有 llm-pi-ai / 有 config 没 providers / 行内写法该拒绝 / 连装两次幂等」，
# 每个用例都验证卸载能原样还原。不碰 ~/.dsh 和 ~/.labai。
node test/setup-cases.mjs
```

```powershell
# 37 项：学生查询门户。登录失败的三种原因分开报 -> 管理员直接设密码（新建 / 覆盖）
# -> 注册校验 -> 重复注册 -> 连错 5 次锁定 -> 管理员重置 -> 重新注册
# -> 用量字段（额度/重置时间/每日明细）-> 改密码 -> 退出 -> 未登录拦截。
# 会建一个临时成员，跑完删干净。
.\.venv\Scripts\python.exe e2e_portal.py
```

```powershell
# 12 项：额度语义。验证 -1 / 0 都表示不限（本月已花超上限也不拦）、真上限照样拦、
# null 回落到 config 默认。直接调内部函数，不走网络、不花钱。
# 「真上限」那组会临时插一条 usage 把已花金额造到 ¥1，测完删掉 —— 所以不管这个账号
# 当月有没有花过钱，结果都一样。
.\.venv\Scripts\python.exe tools\check_limits.py
```

```bash
# Linux / macOS 装之前跑这个：9 组只读检查（平台、Python 版本、venv 与依赖、配置完整性、
# 目录可写、端口占用、服务管理器、防火墙、网关是否在跑）。全部 OK 再 install.sh。
bash doctor.sh
```

```powershell
# 校准：发 N 次大输入请求，前后查余额，看网关记账和实际扣费差多少
# 默认 20 次 × 约 2.7 万 tokens，消耗 0.5 元左右；会建一个测试 Key
.\.venv\Scripts\python.exe tools\calibrate_cost.py
.\.venv\Scripts\python.exe tools\calibrate_cost.py -n 40 -m deepseek-v4-pro
```

```powershell
# 验证一键安装脚本（不碰真实 ~/.dsh）：全新配置 / 已有 llm-pi-ai 冲突检测 / 幂等 / 卸载还原
$T = "C:\tmp\dshtest"
New-Item -ItemType Directory -Force "$T\profiles\desktop" | Out-Null
Set-Content "$T\profiles\desktop\cordis.patch.yml" "- id: ui-theme`n  config:`n    fontSize: 16"
cd dsh-plugin
.\install-labai.ps1 -DshHome $T -Gateway 127.0.0.1 -Key sk-lab-test -Yes
.\install-labai.ps1 -DshHome $T -Uninstall
```

```bash
# 改了 admin.html 之后跑这个：抽 <script> 在 stub DOM 里执行渲染函数，校验
# SVG 结构、柱高/坐标是否为 NaN、饼图百分比是否合计 100%、圆心是不是人民币、
# 今日/本月两根花费条的色段数、占比、合计对不对，同一个人两条颜色是否一致，12 人会不会撞色，
# 成员表里额度上限的「默认 / 单独设 / 不限 / 已用满」四种显示，
# 以及页签顺序、「卡片已删掉」这类结构约束
node winhost/tools/check_charts.mjs                 # 用内置样例
node winhost/tools/check_charts.mjs usage.json      # 用 /gw/api/admin/usage 的真实返回
```

不用装浏览器。想看真实页面就 `admin.bat`，或直接 `http://127.0.0.1:8800/admin?tab=usage&token=<admin_token>`。

## 发版（改了插件代码才需要）

索引源：`https://cdn.jsdelivr.net/gh/Deliver0/dsh-labai-gateway@v1.4.4/index.json`（`@main` 是滚动版，CDN 有数小时缓存）。jsDelivr 打不开时用 `https://raw.githubusercontent.com/Deliver0/dsh-labai-gateway/v1.4.3/index.json`。

DSH format-1 索引的 Git 源必须是 `source.type: "git"` + 规范 https URL + **40 位小写 commit SHA**，不能用 `"github"`、不能填分支名。所以发版是两步提交，避免「索引引用自己」：

```bash
# 1. 先提交并 push 插件代码（别带 index.json）
git add . && git reset -- index.json && git commit -m "release: v1.3.0" && git push

# 2. 把索引锁到第 1 步的提交，只提交索引
node bin/update-index.mjs
git add index.json && git commit -m "chore: pin market index" && git push
```

改版本号时同步 `package.json` 与 `index.json` 的 `version`。要进官方公共目录需向 `awesome-dsh-plugin/awesome-dsh-plugin` 提 PR，实验室内部用自定义索引源更合适。

`.bat` 必须是纯 ASCII + CRLF，`.gitattributes` 里 `*.bat -text` 保证 Git 不改行尾。`.gitignore` 排除了 `config.json`、`.credentials.yaml`、`dsh.json` 等，**只发 `dsh-plugin/`，别把整个 `lab-ai-gateway/` 传上去**。

### README 里那个下载链接为什么走 Release 附件

`update.bat` 的链接指向
`https://github.com/Deliver0/dsh-labai-gateway/releases/latest/download/update.bat`。

**不能用 `raw/main/update.bat`**：GitHub raw 对 `.bat` 返回 `Content-Type: text/plain`，
浏览器会把源码直接铺满页面，同学以为点错了。Release 附件返回
`Content-Disposition: attachment`，点一下才落盘。

两个必须记住的点：

1. **每次发新 release 都要把 `update.bat` 传上去**，否则 `latest/download/` 404，
   README 里那条链接就废了。
2. **附件名只能是 ASCII**。中文名传上去会被 GitHub 静默改成 `default.bat`，
   所以脚本文件名直接就叫 `update.bat`，仓库、附件、下载后的文件名三处一致。

`update.bat` 本身只是引导器——它去下 `main.zip` 取最新的 `install-labai.ps1`。
所以只有改了引导逻辑（URL、提示文案）才需要重传，改 `install-labai.ps1` 不用。


### 发完版怎么让同学更新

**改了模型声明（思考档位、看图、上下文长度这类）时尤其要注意：光推代码没用。**

原因：`Lab436` 的模型声明是**写进每个同学本机**的
`~/.dsh/profiles/desktop/cordis.patch.yml` 里的，不是你服务器上的配置。
分支 ZIP 更新了，他们本机的 YAML 还是老的，除非重跑一次安装脚本。

好消息是重跑完全无痛：

| 让同学做什么 | 会怎样 |
| --- | --- |
| **先完全退出 DSH，再双击 `update.bat`**（推荐） | 从 GitHub 取最新代码 → 重新探测网关 → **复用已存的 Key**（不提示、不用打字）→ 重写配置块。全程无人值守 |
| 先退出 DSH，双击 `一键安装.bat` | 同上，但会问一次 Key，**直接回车**就是沿用 |
| Linux / Mac：`bash 一键安装.sh --repair` | 同一套逻辑，入口换成 bash，全程也不用打字 |
| 从 DSH 插件市场更新 | 只更新插件代码，**不会重写 `lab436` 的模型声明** —— 所以这个办法对本次改动无效 |

`update.bat` 之所以能当「更新」用：它内置 `Invoke-WebRequest` 拉
`https://github.com/Deliver0/dsh-labai-gateway/archive/refs/heads/main.zip`，
解压后取 `install-labai.ps1` 执行。所以永远是 main 分支最新版，不需要发 release、也不需要同学自己删旧的。

配置写入是幂等的：`Update-Cordis` 先用正则把上次的 `BEGIN…END` 整段删掉再写新的，
所以重跑不会重复、也不会破坏同学自己其它的 provider 配置。

`-Repair` 找 Key 的顺序是**三选一，命中即停**：

| 顺序 | 来源 | 什么机器会命中 |
| --- | --- | --- |
| 1 | `%USERPROFILE%\.labai\dsh.json` 的 `key` | 正常跑过本脚本的机器 |
| 2 | `cordis.patch.yml` 里 `lab436` 段的 `Authorization: "Bearer sk-lab-…"` | 老版本脚本装的机器（它只写配置、不写状态文件） |
| 3 | DSH 凭据库 `~/.dsh/.credentials.yaml` 的 `LABAI_API_KEY` | 更早走 `bin/setup.mjs` 那套「插件」安装的机器 —— 它的 `lab436` 段只有 `baseURL`、没有 Bearer |

三处都只认 `sk-lab-` 前缀，所以同学自己配的中转站 Key 不会被误抓。
三个都没有才报「状态文件和现有配置里都没找到」。

**`update.bat` / `一键安装.bat` 每次都会重新下载 `install-labai.ps1`**，固定落在
`%LOCALAPPDATA%\LabAI\`，不再复用「下载」文件夹里第一次留下的那份。
这条是被真实事故逼出来的：v1.4.1 修好了 `-Repair`，同学双击后屏幕上却还是 v1.4.0
的报错，因为旧 `update.bat` 先看同目录有没有 `install-labai.ps1`，有就直接跑那份陈年副本。
`一键安装.bat` 现在也是先下新的，下载失败才回退到同目录副本（离线发整个文件夹仍可用）。

**必须先关 DSH，这不是可选项**：配置只在 DSH **启动时读一次**。开着跑脚本也能写成功，
但界面里还是老配置，同学会以为没生效、然后反复重跑。所以通知里要写成
「先把 DSH 完全退出（托盘图标右键 → 退出），再双击，跑完重新打开」。

可以发给同学的一句话：

> 先把 DSH 完全退出（托盘图标右键 → 退出），再双击`update.bat`，看到 Done 就把 DSH 重新打开。
> 这次多了两个功能：模型菜单里能选思考档位，切到 Flash 可以直接粘贴图片。

## 同学说连不上了 / 想卸载

README 里只留了「怎么装」和「更新了什么」，这两类问题改成管理员按需回答。

### 连不上了

九成是网关换了 IP，或者他换了网。让同学**先把 DSH 完全退出**（托盘图标右键 → 退出），
再双击 `update.bat`（或 Linux/Mac 上跑 `bash 一键安装.sh --repair`）。
它会重扫网关、把新地址写进配置，Key 用上次存的，不用重新申请。

还不行就照屏幕上的报错对：

| 屏幕上写的 | 意思 | 怎么办 |
| --- | --- | --- |
| 找不到网关 | 没连校园网 / 网关那台机器没开 | 确认他连着校园网；再看网关服务在不在 |
| 这个 Key 不允许从 x.x.x.x 使用 | IP 变了 | 让他再跑一次 update.bat；还不行就重发一把 Key |
| 本机记着的 Key 都失效了 | Key 被吊销或换过，本机留的是旧的 | 管理页重发一把，让他跑 `.\install-labai.ps1 -Key sk-lab-新Key` |
| 当前请求的额度已用尽 | 本月花超了 | 管理面板里调高额度，或等下月 1 日 |
| cordis.patch.yml 里已经有一段 llm-pi-ai | 他自己配过中转站 | 按屏幕提示手工加，或参考下面「模型选择里找不到 Lab436 分组」 |

还有一类报错**不出在脚本里，出在 DSH 里**：同学发一句话，DSH 回「本轮运行失败 / API 密钥无效」。
这几乎是配置里那把 Key 已经不能用了 —— 换过 Key、被吊销、或者早期版本的脚本把测试用的假 Key
写进了配置。让他重跑一次 `update.bat` 就行：v1.4.3 起脚本会先拿 `/v1/models` 验一遍，
失效的 Key 会被跳过并说清楚原因，不会再原样写进去。

顺带一个坑：如果网关就装在同学自己这台机器上（管理员本机调试），配置里写 `127.0.0.1`
是过不了 Key 白名单的（`allowed_ips` 一般是 `10.x` 段），请求会 403。v1.4.3 起脚本探测到
回环地址会自动换成这台机器的真实网卡地址。

最后一招：让他把 `一键安装.bat` 再跑一遍，问 Key 的时候直接回车沿用。

### 想卸载

只删脚本自己写的那一段，他自己的其它 provider 配置不动。

**Windows**：在解压出来的文件夹里开 PowerShell，跑

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\install-labai.ps1 -Uninstall
```

**Linux / Mac**：在仓库目录里跑 `bash 一键安装.sh --uninstall`。

跑完让他重启 DSH。

## 模型选择里找不到 Lab436 分组

先看配置里 `lab436` 是挂在**哪个插件**下面的。

**正确写法：挂在 `llm-pi-ai` 里。**

```yaml
- id: llm-pi-ai
  config:
    providers:
      lab436:
        displayName: Lab436
        api: openai-completions
        baseURL: http://127.0.0.1:8801/v1
        apiKeyEnv: LABAI_API_KEY
```

**错误写法：再挂一个 `dsh-newapi-provider` 实例。** 这是早期版本的做法，也是这一页曾经排查不出来的原因：

`dsh-newapi-provider` 的 HTTP 路由前缀是写死的常量 `/newapi-provider/api/`，不随 `providerId` 变；
DSH 的 `webServer.register()` 按 `(kind, path)` 判重，第二次注册直接
`throw new Error('webserver: duplicate prefix route ...')`，**整个实例随之失效** ——
模型选择里没有这一组，日志里也只有一行不起眼的报错。所以一个 profile 里只能有一个
`dsh-newapi-provider` 实例，要加第二组必须换插件。

`llm-pi-ai` 是 DSH 内置的，一个实例可以挂任意多个 provider，各自有 `displayName`，
不注册新路由，天然没有这个冲突。`setup.mjs` 现在写的就是这种。

排查顺序：

1. **`--dump-config` 里有没有 `lab436`**（见下），没有就是没写进配置或版本不支持 `llm-pi-ai`。
2. **改完配置要完全退出 DSH 再打开**（托盘也要退），它只在启动时读 `cordis.patch.yml`。
3. **代理和网关都活着**：`curl -s --noproxy "*" http://127.0.0.1:8801/v1/models`
   应该返回两个模型。8801 是 DSH 里的本地代理，8800 是网关本体，两个都要在。

想确认配置有没有被真正加载，用临时 profile 合成一次（不会动到桌面版）：

```bash
mkdir -p ~/.dsh/profiles/labtest
cp ~/.dsh/profiles/desktop/{cordis.patch.yml,cordis.yml,package.json,pnpm-workspace.yaml} ~/.dsh/profiles/labtest/
# 给 labtest 的 node_modules 建目录联接指向 desktop（PowerShell）
New-Item -ItemType Junction -Path "$env:USERPROFILE\.dsh\profiles\labtest\node_modules" `
  -Target "$env:USERPROFILE\.dsh\profiles\desktop\node_modules"
dsh --profile labtest --dump-config | grep -A 16 "id: llm-pi-ai"
```

输出里能看到 `displayName: Lab436` 就说明配置本身没问题，问题在运行时。
用完记得删掉 `labtest`（`node_modules` 是联接，删的时候只删链接）。

还想确认界面里真的出现了这一组，可以起一个临时实例，用无头浏览器点开模型选择器读文字：
`node winhost/tools/_cdp_probe3.mjs "http://127.0.0.1:2731/?token=..."`，
输出里应该出现 `Lab436` 这一行分组名。

## 边界

- 每人一把 Key、网关只存哈希、可绑来源 IP、按人限额与审计，都在网关侧，插件不削弱这些。
- 不防能物理接触同学电脑的人：`~/.labai/dsh.json` 是明文，这是本地代理方案的固有代价。
- `labId` 只防误连，不是认证；同网段刻意伪造 `/healthz` 可以冒充，威胁模型里不考虑。
- 请求体会缓冲到内存（上限 16MB）以便重试时重放，不适合传大文件。
- 代理只监听 `127.0.0.1`，不对局域网暴露。
