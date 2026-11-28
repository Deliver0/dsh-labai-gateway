# 实验室 AI 网关 · DSH 接入

## 第 1 步：装 DSH

打开 <https://www.deepseek.com/harness/> 下载 Windows 版，装完**启动一次再关掉**。

要求 Windows 10 / 11。已经装过就跳过这步。

> 网关只在校园网内可达。手机热点、家里宽带都不行。

## 第 2 步：完全退出 DSH

托盘图标右键退出，任务管理器里也不该再有 DeepSeek Harness。

只点窗口右上角的 × 不算退出 —— 配置被占着的话改不进去。

## 第 3 步：下载 [一键安装.bat](https://raw.githubusercontent.com/Deliver0/dsh-labai-gateway/main/%E4%B8%80%E9%94%AE%E5%AE%89%E8%A3%85.bat) 并运行

- 提示「此文件不安全 / 未知发布者」→ 点「更多信息」→「仍要运行」。
- 蓝底的 SmartScreen 窗口 → 点「更多信息」→「仍要运行」。

脚本会自己找网关（大概十几秒），然后问你两件事：

```text
  你的姓名 > 张三
  你的邮箱 > zhangsan@lab.local
```

邮箱随便填一个能认出你的就行，组里别重名。学号邮箱、QQ 邮箱都行。

## 第 4 步：等管理员回复

屏幕上会出现一个申请码，把它发给管理员（微信、群里都行）。

**别关那个黑窗口** —— 管理员点通过之后，它自己会装好。

## 第 5 步：选模型，发一句话

重新打开 DSH，新建对话，点模型选择，找到 **`Lab436`** 分组：

![在模型选择里找 Lab436 分组](docs/choose-model.png)

| 模型 | 什么时候用 |
| --- | --- |
| `DeepSeek Flash` | 日常对话、写代码、改文档。回答快，也便宜 |
| `DeepSeek V4 Pro` | 数学、逻辑、长链条推理。会先想一段再回答，慢一些、也贵一些 |

> 你平时用的 `v4.1-flash` 就是这里的 `DeepSeek Flash`，同一个模型，换了个名字而已。

随便发一句话，能正常回答就通了。

## 连不上了？

九成是网关换了 IP，或者你换了网。

**先试这个**：下载 [修复连接.bat](https://raw.githubusercontent.com/Deliver0/dsh-labai-gateway/main/%E4%BF%AE%E5%A4%8D%E8%BF%9E%E6%8E%A5.bat) 并运行。
它会重新找一遍网关、把新地址写进配置，Key 用上次存的，不用重新输入。看到「修好了」就重启 DSH。

还不行，看屏幕上具体报什么错：

| 屏幕上写的 | 意思 | 怎么办 |
| --- | --- | --- |
| 找不到网关 | 没连校园网 / 网关那台机器没开 | 确认连着校园网，问管理员网关开没开 |
| 这个 Key 不允许从 x.x.x.x 使用 | 你的 IP 变了 | 再跑一次修复连接；还不行就让管理员重新发一把 |
| 当前请求的额度已用尽 | 今天花超了 | 找管理员调高你这条额度，或者明天再来 |
| 你的 cordis.patch.yml 里已经有一段 llm-pi-ai | 你自己配过中转站 | 按屏幕提示手工加一段，或者找管理员 |

最后一招：把 [一键安装.bat](https://raw.githubusercontent.com/Deliver0/dsh-labai-gateway/main/%E4%B8%80%E9%94%AE%E5%AE%89%E8%A3%85.bat) 再跑一遍。它会沿用上次的 Key，不会重复申请。

**别自己改 DSH 里的地址，也别把 Key 转给别人。**

## 卸载

把 [install-labai.ps1](https://raw.githubusercontent.com/Deliver0/dsh-labai-gateway/main/install-labai.ps1) 下载到任意文件夹，
在那个文件夹里开 PowerShell 跑：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\install-labai.ps1 -Uninstall
```

它只会删掉自己写的那一段，你原来的配置不动。然后重启 DSH。

## 它是怎么工作的

一句话：**管理员拿一个组账号连到 DeepSeek 官网，你的 DSH 通过实验室网关借这个组账号说话**。
钱从组账号扣，网关记一笔是谁用的。

![原理图：你的电脑 → 实验室网关 → DeepSeek 官网](docs/how-it-works.svg)

所以不用自己充钱，也不用管网关在哪台机器上。但 **Key 别转给别人** ——
绑了 IP 的 Key 换台机器就用不了，没绑 IP 的谁拿到都能用，用量全算在你头上。
