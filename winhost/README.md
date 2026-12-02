# winhost · 管理员端（网关）

这是**管理员那台机器**上跑的东西：网关、管理面板、用量记账、学生查询门户。
同学不需要这个目录 —— 他们只装 `dsh-plugin/` 里的插件。

**Windows、Linux、macOS 都能跑**，`app.py` 是同一份，区别只在启动脚本。

## 三步跑起来

### Windows

```powershell
# 1. 装依赖（会建 .venv，第一次约 1-3 分钟）
#    右键 install.bat -> 以管理员身份运行；或者手动：
powershell -ExecutionPolicy Bypass -File .\setup.ps1

# 2. 启动 + 打开管理面板
#    双击 admin.bat（会自己拉起网关、带上令牌打开浏览器）
#    想放到桌面当图标：
.venv\Scripts\python.exe tools\make_shortcut.py
```

### Linux / macOS

```bash
# 0. 先自检（只读，不联网、不花钱）
bash doctor.sh

# 1. 安装（建 venv、装依赖、生成配置、问 Key、可选开机自启）
bash install.sh

# 2. 打开管理面板（没在跑会自动拉起）
bash admin.sh
```

`install.sh` 会问要不要装成 systemd / launchd 服务（开机自启、崩溃自动重启）。
不想装就 `bash install.sh --no-service`，之后手动 `bash start.sh`。

第一次运行会让你填 DeepSeek 的 Key，然后生成 `config.json`
（随机 `admin_token` / `jwt_secret`，不会用模板里的空值）。

## 目录

| 文件 | 作用 | Win | Linux/Mac |
| --- | --- | --- | --- |
| `app.py` | 全部后端：转发、鉴权、记账、额度、门户 | ✓ | ✓ |
| `manage.py` | `start` / `stop` / `status` | ✓ | ✓ |
| `admin.html` | 管理面板（挂在 `/admin`） | ✓ | ✓ |
| `static/index.html` | 网页聊天界面（挂在 `/`） | ✓ | ✓ |
| `static/my.html` | 学生自助查询页（挂在 `/my`） | ✓ | ✓ |
| `setup.ps1` / `install.bat` | 首次安装 | ✓ | — |
| `install.sh` | 首次安装 | — | ✓ |
| `doctor.sh` | 装前环境自检（只读） | — | ✓ |
| `start.bat` / `stop.bat` | 起停 | ✓ | — |
| `start.sh` / `stop.sh` | 起停 | — | ✓ |
| `admin.bat` / `admin.sh` | 确保网关在跑 + 打开管理面板 | ✓ | ✓ |
| `setkey.py` / `setkey.bat` / `setkey.sh` | 换 DeepSeek Key | ✓ | ✓ |
| `tools/launch.py` | 桌面快捷方式背后的启动器（无窗口） | ✓ | — |
| `tools/make_shortcut.py` | 生成桌面图标 / 开机自启 | ✓ | — |
| `tools/calibrate_cost.py` | 用账户余额校准记账口径 | ✓ | ✓ |
| `tools/members_bulk.py` | 批量停用 / 恢复成员（排查「到底是谁在花钱」的隔离实验） | ✓ | ✓ |
| `tools/check_limits.py` | 额度语义自检（`-1` = 不限，不花钱、不走网络） | ✓ | ✓ |
| `tools/check_charts.mjs` | 管理页渲染自检 | ✓ | ✓ |
| `e2e_*.py` | 端到端自检（审批链路 / 门户） | ✓ | ✓ |

## 模型能力

| | 看图 | 思考档位 |
| --- | --- | --- |
| `deepseek-flash` | **支持** | 关 / 低 / 高 / 最高 |
| `deepseek-v4-pro` | 不支持 | 关 / 低 / 高 / 最高 |

思考默认是开着的。同学在模型菜单里能选档位，选「关」上游就真的不算思考 token。
要传图必须切到 Flash。

## 会生成但不入库的东西

`config.json`（真密钥）、`data/labai.db`（成员与用量）、`logs/`、`.venv/` —— 都写进了 `.gitignore`。
升级代码时别把它们删了。

## 更多

- 部署细节、额度、对账、发 Key、门户管理：[`../ADMIN.md`](../ADMIN.md)
- Linux / macOS 完整说明：[`../../../docs/07-Linux主机方案.md`](../../../docs/07-Linux主机方案.md)
