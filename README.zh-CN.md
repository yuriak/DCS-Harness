# DCS-Harness 2.0 · 第一版候选

[English](README.md) · [浏览扩展](https://github.com/yuriak/DCS-Harness-Addons/blob/main/README.zh-CN.md) · [1.x 迁移](docs/migration.md) · [任务创作与交接](docs/authoring.md) · [扩展开发](docs/addons.md)

![DCS-Harness 横幅](assets/dcs-harness-banner.png)

通过自己的编程 Agent 或 JSON 命令行检查 DCS World 任务、比较修改、观察正在运行的任务，按需安装玩法和工具。玩家决定玩法并保留接管权。核心离线使用无需账号、游戏、浏览器或官方扩展。本候选仍需玩家参与实飞与原生客户端验证。暂停自动化会保留同局有效的菜单与订阅，接管和停止会撤权。项目由社区独立开发，与 Eagle Dynamics 无隶属关系。

## 从空工作区开始

在核心仓库根目录使用 Python 3.12 或更新版本。首次安装需要能获取 Python 依赖。Windows 用 `setup.bat --profile offline`，虚拟环境解释器位于 `runtime\v2\venv\Scripts\python.exe`。命令行会自动切换到本地环境。

```sh
sh setup.sh --profile offline
python3 tools/src/py/dcs_harness.py doctor
python3 tools/src/py/dcs_harness.py capabilities
python3 tools/src/py/dcs_harness.py describe catalog
python3 tools/src/py/dcs_harness.py --args-json '{"path":"copy.miz"}' mission inspect
```

最后一条需要已有任务副本。跨目录调用驻留进程时请填写绝对路径。私密参数通过 `--args-json -` 从标准输入读取。先看 `ok`，再逐层查看检查结论、时间和证据。可选程序缺失时可继续使用其他功能。

| 安装选项 | 提供的能力 | 额外条件 |
| --- | --- | --- |
| offline | 机型挂载目录、归档及数据表检查、差异、文件复盘、扩展管理 | 无需子模块 |
| author | 增加任务生成和对象读回 | pydcs c6e16c8、pyproj |
| live | 增加在线观察和受控操作 | DCS-gRPC 9bb12cf、游戏和玩家配置好的 hook |
| full | 同时创作和联机 | 上述两个子模块 |
| development | 创作和离线回归所需的 RPC 绑定 | 两个子模块，无需启动游戏 |

参见[锁定版本](tools/upstream.json)和[依赖](pyproject.toml)。只初始化所选功能需要的子模块。当前未提交候选请先看[迁移说明](docs/migration.md)。若任务依赖 MIST 或 MOOSE，还需确认任务内实际加载成功。

## 加入已有局或开始游戏

玩家可自行在 DCS 载入任务。可选的 Windows 自动化见独立包 sim.dcsctl，受管载入可能重写服务器配置或重启进程。安装器只检查玩家给出的目录，不安装 hook、开启 Eval 或开放端口。

```sh
git submodule update --init third_party/dcs-grpc
sh setup.sh --profile live --dcs-install-dir "/mnt/d/DCS World" --saved-games-dir "/mnt/c/Users/PLAYER/Saved Games/DCS" --client-host 127.0.0.1
python3 tools/src/py/dcs_harness.py session attach
python3 tools/src/py/dcs_harness.py status
python3 tools/src/py/dcs_harness.py ui start
python3 tools/src/py/dcs_harness.py control takeover
python3 tools/src/py/dcs_harness.py ui stop
```

替换示例路径和客户端地址，WSL 环境请按实际网络设置填写。先核对连接、局标识、模拟时间和实际槽位，再授权写入。命令行按需启动本工作区唯一的驻留进程。侧屏使用返回的本机网址，关闭页面不结束任务。[控制与恢复](skills/operation/references/control.md)说明授权、F10、等待、未知效果和退出。

## 按需选择

- [制作或修改任务](docs/authoring.md)。生成候选副本，比较 ME 另存版，逐项确认变更，飞行后整理证据。
- [浏览 DCS-Harness Addons](https://github.com/yuriak/DCS-Harness-Addons/blob/main/README.zh-CN.md)。试试[三门计时挑战](https://github.com/yuriak/DCS-Harness-Addons/tree/main/training.timer)、[港口联络](https://github.com/yuriak/DCS-Harness-Addons/tree/main/game.director)或[离线天气改编教程](https://github.com/yuriak/DCS-Harness-Addons/tree/main/examples.weather-remix)。各包可独立安装。用 `examples list` 查看已启用的教程，或参照[扩展开发指南](docs/addons.md)制作自己的扩展。
- [连接 Agent](skills/operation/references/connected.md)。默认 Passive 可主动查询和等待。原生提醒需要玩家明确同意，并按 agent.codex 或 agent.claude 包内说明从自己的终端配对。无需向核心提交模型账号密钥。
- [排错](skills/operation/SKILL.md)。用 `doctor` 查安装项，`doctor probe` 查现场，`agent status` 查投递，`control history` 查未知效果。保管好运行目录，安装或更新后重启驻留进程。
- [开发与验收](docs/verification.md)。模拟器效果须独立确认。另见[集成参考](skills/integration/SKILL.md)与[更新记录](CHANGELOG.md)。

核心采用 [Apache 2.0](LICENSE)，第三方组件和玩家资产遵循各自的许可。
