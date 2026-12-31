# DCS-Harness

![DCS-Harness](assets/dcs-harness-banner.png)

<p align="center">
  <a href="README.md">English</a> ·
  <a href="#从空工作区开始">快速上手</a> ·
  <a href="https://github.com/yuriak/DCS-Harness-Addons/blob/main/README.zh-CN.md">官方扩展</a> ·
  <a href="docs/workflows.md">Python 与命令行</a> ·
  <a href="docs/skills.md">Agent 技能</a>
</p>

**从一份 DCS World 任务，到一次飞行，再到一份复盘。** 把 `.miz` 文件交给你常用的编程 Agent，或者直接使用命令行。DCS-Harness 可以读出任务安排、核对修改范围，也能在你入座后连接 DCS，记录这趟飞行。

[2.1.0rc1 候选版](CHANGELOG.md) · Python 3.12 · Windows 与 WSL · [Apache 2.0](LICENSE)

## 这次想怎么飞？

| 从哪里开始 | 可以这样告诉 Agent | 你会得到什么 |
| --- | --- | --- |
| [已有任务](docs/authoring.md) | “朋友想一起飞，哪个槽位能进？第一段大概要飞多久？” | 玩家和联机槽位、航段估时，以及可能推迟出发的激活条件 |
| [新建任务](docs/workflows.md#first-useful-change) | “给我们两个 A-10C 联机槽位，再做个早上六点出发的版本。” | 两份任务文件，以及对照原件的修改检查 |
| [已经入座](#加入正在进行的飞行) | “帮我记一下这趟飞行，落地后一起看看什么时候接地。” | 本局事件时间线、飞机状态采样和记录缺口说明 |
| [落地复盘](docs/workflows.md#finish) | “我们实际飞了计划中的哪几段？哪些地方还缺记录？” | 带时间线、关键决策与待确认事项的交接记录 |

核心负责处理文件、连接游戏、记录事实和管理控制权。Agent 根据你的目标安排下一步。[官方扩展库](https://github.com/yuriak/DCS-Harness-Addons/blob/main/README.zh-CN.md)提供可选的玩法、角色指南和外部工具接入。

## 从空工作区开始

使用 **2.1 源码**或解压后的联合发行包。准备好 Python 3.12，首次安装可联网获取依赖，也可使用[本地依赖缓存](docs/dependencies.md)。离线入门无需启动 DCS 或登录 Agent 账号。

用 Git 获取时只需克隆核心仓库。已有联合发行包就直接进入解压目录，跳过下面两行。GitHub 自动生成的源码 ZIP 不包含子模块内容。如果根目录缺少 `start.py`，请先切换到 2.1 对应版本。

```sh
git clone https://github.com/yuriak/DCS-Harness.git
cd DCS-Harness
```

| 在核心目录下操作 | Windows PowerShell | WSL |
| --- | --- | --- |
| 获取配套扩展，**仅 Git 用户需要** | `.\start.bat fetch` | `sh start.sh fetch` |
| 准备离线环境 | `.\start.bat setup --profile offline` | `sh start.sh setup --profile offline` |
| 检查安装结果 | `.\start.bat doctor` | `sh start.sh doctor` |
| 阅读飞行设计指南 | `.\start.bat addons read knowledge.flight` | `sh start.sh addons read knowledge.flight` |

在诊断结果里确认 `offline_ready` 为真。也可以双击 **start.bat** 或直接运行 **`sh start.sh`** 打开菜单。Windows 和 WSL 请分别使用独立目录。

### 检查第一份任务

把任务副本命名为 `flight.miz`，放进核心目录。在同一目录新建 `request.json`，写入以下内容。

```json
{"path":"flight.miz","limit":5}
```

PowerShell 运行 `.\start.bat --args-json "@request.json" mission overview`，WSL 运行 `sh start.sh --args-json @request.json mission overview`。从 `data.slots` 查看槽位，从 `data.groups` 查看编组和航段估时。保留源文件的 `digest` 供后续比对。这个步骤不会修改任务。

**手头没有任务？** 用 `author` 配置试试[双机任务 Python 示例](docs/workflows.md#first-useful-change)。想试玩法时，先用 `addons source` 核对来源、`addons read ID` 阅读指南，再用 `use ID` 审阅启用计划。可执行扩展会以你的本地用户权限运行。

## 加入正在进行的飞行

用 `doctor paths` 查找游戏目录和 Saved Games 配置。按[安装指南](docs/workflows.md#setup)准备 `live` 或 `full` 环境，使用玩家已安装的 DCS-gRPC 和客户端可达的地址。安装器不会更改游戏钩子、Eval 设置或防火墙。

玩家进入座舱后，在 WSL 运行以下命令。Windows 可把 `sh start.sh` 换成 `.\start.bat`。

```sh
sh start.sh session attach
sh start.sh session status
sh start.sh ui start
```

核对当前任务、已占用的飞机和模拟时钟，打开 `ui start` 返回的本机网址。只读观察无需授予写入权限。玩家可以在面板暂停自动化或接管。

> **紧急接管**时，在当前工作区运行 `.\start.bat --backend server control takeover` 或 `sh start.sh --backend server control takeover`。DCS 仍会运行，独立任务脚本也可能继续执行。详见[清理与恢复](skills/operation/references/control.md)。

## 继续探索

- [观察变化与飞行复盘](docs/workflows.md) · [任务改编与交接](docs/authoring.md) · [被动收件箱与可选客户端](skills/operation/references/connected.md)
- [选择 Agent 技能](docs/skills.md) · [开发自己的扩展](docs/addons.md) · [DCS 集成参考](skills/integration/references/task-index.md)
- [升级与回退](docs/migration.md) · [依赖说明](docs/dependencies.md) · [验证范围与限制](docs/verification.md)

DCS-Harness 是独立的社区项目，与 Eagle Dynamics 无隶属关系。第三方软件和玩家资产遵循各自的许可。
