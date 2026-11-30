# winhost · 管理员端（网关）

这是**管理员那台机器**上跑的东西：网关、管理面板、用量记账、学生查询门户。
同学不需要这个目录 —— 他们只双击 `dsh-plugin/一键安装.bat`。

## 三步跑起来

```powershell
# 1. 装依赖（会建 .venv，第一次约 1-3 分钟）
#    右键 install.bat -> 以管理员身份运行；或者手动：
powershell -ExecutionPolicy Bypass -File .\setup.ps1

# 2. 启动 + 打开管理面板
#    双击 admin.bat（会自己拉起网关、带上令牌打开浏览器）
#    想放到桌面当图标：
.venv\Scripts\python.exe tools\make_shortcut.py
```

第一次运行 `setup.ps1` 会让你填 DeepSeek 的 Key，然后生成 `config.json`
（随机 `admin_token` / `jwt_secret`，不会用模板里的空值）。

## 目录

| 文件 | 作用 |
| --- | --- |
| `app.py` | 全部后端：转发、鉴权、记账、额度、门户 |
| `admin.html` | 管理面板（挂在 `/admin`） |
| `static/index.html` | 网页聊天界面（挂在 `/`） |
| `static/my.html` | 学生自助查询页（挂在 `/my`） |
| `manage.py` | `start` / `stop` / `status` |
| `admin.bat` | 一键：确保网关在跑 + 打开管理面板 |
| `setup.ps1` / `install.bat` | 首次安装：venv、依赖、防火墙、配置 |
| `tools/launch.py` | 桌面快捷方式背后的启动器（无窗口） |
| `tools/make_shortcut.py` | 生成桌面图标 / 开机自启 |
| `tools/calibrate_cost.py` | 用账户余额校准记账口径 |
| `tools/members_bulk.py` | 批量停用 / 恢复成员（排查「到底是谁在花钱」的隔离实验） |
| `tools/check_limits.py` | 额度语义自检（`-1` = 不限，不花钱、不走网络） |
| `tools/check_charts.mjs` | 管理页渲染自检 |
| `e2e_*.py` | 端到端自检（审批链路 / 门户） |

## 会生成但不入库的东西

`config.json`（真密钥）、`data/labai.db`（成员与用量）、`logs/`、`.venv/` —— 都写进了 `.gitignore`。
升级代码时别把它们删了。

## 更多

部署细节、额度、对账、发 Key、门户管理都在 [`../ADMIN.md`](../ADMIN.md)。
