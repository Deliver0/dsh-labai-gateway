# Linux / macOS 主机方案

和 [04-Windows主机方案.md](04-Windows主机方案.md) 是同一个东西，只是宿主机换成 Linux 或 Mac。
`app.py` 本身跨平台，区别全在启动脚本。

---

## 一、需要什么

| | 最低 | 建议 |
| --- | --- | --- |
| 系统 | Ubuntu 20.04 / macOS 11 | Ubuntu 22.04+ / macOS 13+ |
| Python | 3.10 | 3.12 |
| 内存 | 1 GB | 2 GB |
| 磁盘 | 500 MB | 1 GB |
| 网络 | 能访问 `api.deepseek.com` | 同上 |
| DeepSeek | 一个 API Key（`sk-` 开头） | 账户里有余额 |

不需要 Docker，不需要 root（装 systemd 服务时可选，会问）。

---

## 二、装

把整个仓库拷到目标机器，进 `winhost/` 目录。

### 先自检（建议）

```bash
cd winhost
bash doctor.sh
```

它只读、不联网、不花钱，逐项告诉你 Python 版本够不够、端口空不空、有没有服务管理器。
全部 OK 再往下走。

### 安装

```bash
bash install.sh
```

会依次做：

1. 找 Python 3.10+（找不到会告诉你对应发行版怎么装）
2. 建 `.venv`，装依赖（先试清华镜像，失败切官方源）
3. 生成 `config.json`（已有文件则只补缺的字段，密钥一个不动）
4. 问你要 DeepSeek API Key
5. 测一次连通性
6. 放行防火墙端口（ufw / firewalld，需要权限；没有就跳过）
7. 问要不要装开机自启

装完会打印管理面板地址、管理员令牌、局域网地址。**把管理员令牌记下来**，它相当于总钥匙。

### 不想要开机自启

```bash
bash install.sh --no-service
```

之后手动 `bash start.sh` 起、`bash stop.sh` 停。适合临时试用或没有 systemd 的环境（比如某些容器）。

---

## 三、开机自启是怎么回事

`install.sh` 默认会问你，回答 y 就装。三个平台三种机制：

| 系统 | 机制 | 效果 | 看日志 |
| --- | --- | --- | --- |
| Linux（root 装的） | systemd 系统服务 | 开机就起，崩了 5 秒后自动重启 | `sudo journalctl -u labai-gateway -f` |
| Linux（普通用户装的） | systemd 用户服务 | 登录后起；开了 lingering 才能开机就起 | `systemctl --user status labai-gateway` |
| macOS | launchd | 登录后起，崩了自动重启 | `tail -f logs/service.log` |

不装也能用，只是**机器重启后要手动 `bash start.sh`**。

常见操作：

```bash
# Linux 系统服务
sudo systemctl status labai-gateway     # 看状态
sudo systemctl restart labai-gateway    # 重启（改完 config.json 用这个）
sudo systemctl stop labai-gateway       # 停止

# Linux 用户服务（前面加 --user）
systemctl --user restart labai-gateway

# macOS
launchctl list | grep labai             # 看是否加载
launchctl unload ~/Library/LaunchAgents/top.labai.gateway.plist   # 卸载
```

---

## 四、装完怎么用

```bash
# 看状态（端口、局域网地址、额度、Key 指纹）
.venv/bin/python manage.py status

# 打开管理面板（浏览器）
bash admin.sh
```

管理面板：加人、发邀请码、改额度、看用量、看对账。
学生查自己的额度：`http://<本机IP>:8800/my`（端口以 config.json 为准）。

自检：

```bash
.venv/bin/python e2e_approval.py   # 审批 + 额度链路
.venv/bin/python e2e_portal.py     # 学生门户
.venv/bin/python tools/check_limits.py   # 额度语义（含 -1 = 不限）
```

这三个都不花真钱，也不改你的数据（临时改动会还原）。

---

## 五、和学生那边怎么接

学生不装在你这台机器上。他们各自装 DSH 插件，填你给的 Key 和地址：

1. 你在管理面板加人，拿到邀请码 / API Key
2. 把 `dsh-plugin/README.md` 发给同学
3. 同学在自己电脑上装插件，粘贴 Key
4. 地址填你机器的局域网 IP（`manage.py status` 会打印）

Linux 主机做服务端，学生用 Windows/Mac/Linux 客户端，都能连。

---

## 六、和 Windows 版的区别

| | Windows | Linux / macOS |
| --- | --- | --- |
| 安装 | 双击 `install.bat` | `bash install.sh` |
| 装前自检 | 无 | `bash doctor.sh` |
| 启动 | `start.bat` | `bash start.sh` |
| 停止 | `stop.bat` | `bash stop.sh` |
| 换 Key | `setkey.bat` | `bash setkey.sh` |
| 管理面板 | `admin.bat` | `bash admin.sh` |
| 开机自启 | 计划任务（登录触发） | systemd / launchd |
| 防火墙 | New-NetFirewallRule | ufw / firewalld |
| 运行环境 | `.venv\Scripts\python.exe` | `.venv/bin/python` |
| 防睡眠 | `powercfg` 关掉待机 | 服务器一般不睡；桌面版要用系统设置关 |

`app.py`、`manage.py`、`check.py`、`setkey.py`、两个 `e2e_*.py`、`tools/` 下的脚本两个平台**完全同一份**。

---

## 七、常见问题

**`bash: install.sh: Permission denied`**

脚本没执行权限，用 `bash install.sh` 调（不依赖 +x），或者 `chmod +x install.sh`。

**装依赖时卡住或超时**

国内访问官方 PyPI 慢。脚本已经先试清华镜像，如果两个都慢，检查这台机器能不能上外网：

```bash
curl -I https://pypi.tuna.tsinghua.edu.cn/simple
```

**装完别的机器连不上**

1. 本机先试：`curl http://127.0.0.1:8800/healthz`
2. 本机局域网 IP 试：`curl http://<本机IP>:8800/healthz`
3. 都不行看防火墙：`sudo ufw status` 或 `sudo firewall-cmd --list-ports`
4. 是云服务器还要去控制台的安全组放行端口

**重启后要手动起**

说明没装成开机自启。看第三节；普通用户装的 systemd 服务需要 lingering：

```bash
sudo loginctl enable-linger $USER
```

**改了 config.json 没生效**

config 是启动时读的，要重启：

```bash
sudo systemctl restart labai-gateway    # 系统服务
# 或
bash stop.sh && bash start.sh
```

**想换端口**

```bash
bash install.sh --port 9000
```

或者直接改 `config.json` 里的 `port`，然后重启。

**端口被别的东西占了**

```bash
.venv/bin/python manage.py status       # 看是谁
sudo ss -ltnp | grep 8800               # 更详细
```

---

## 八、目录说明

```
winhost/
├── install.sh          安装（Linux / macOS）
├── doctor.sh           装前自检，只读
├── start.sh / stop.sh  起停
├── admin.sh            起服务 + 开管理面板
├── setkey.sh           换 API Key
├── manage.py           底层命令（跨平台）
├── app.py              全部业务逻辑（跨平台）
├── config.json         配置（含密钥，别外传）
├── data/labai.db       数据库（成员、用量、额度、对账快照）
└── logs/service.log    服务日志（systemd 装的会同时进 journalctl）
```

`config.json` 和 `data/` 是唯一有状态的东西，备份这两个就能完整恢复。
