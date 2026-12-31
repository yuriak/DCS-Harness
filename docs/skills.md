# Agent skills · Agent 技能索引

Start with the player's request and load the narrowest guide. Core includes two skills. Seven more are indexed in the [official collection](https://github.com/yuriak/DCS-Harness-Addons). A guide is readable before activation. Only a reviewed package can provide executable operations.

先按玩家需求选择技能。核心自带两项，官方扩展另有七项。阅读技能不会启用扩展、连接客户端或授权游戏写入。下面的链接便于在 GitHub 浏览，实际操作以本机所选版本为准。

## Choose a guide · 按任务选择

| Goal · 目标 | Guide · 技能 | First step · 第一步 |
| --- | --- | --- |
| Run Harness or recover a connection · 操作与恢复 | [operation](../skills/operation/SKILL.md) | `doctor` → [control and recovery](../skills/operation/references/control.md) |
| Choose an API or inspect a mission · 选择接口或读图 | [integration](../skills/integration/SKILL.md) | [Task index](../skills/integration/references/task-index.md) → `describe mission overview` |
| Plan, teach or debrief · 任务设计、教学与复盘 | [flight-design](https://github.com/yuriak/DCS-Harness-Addons/blob/main/knowledge.flight/skills/flight-design/SKILL.md) | `addons read knowledge.flight` |
| Adapt a live scenario · 动态导演 | [directing](https://github.com/yuriak/DCS-Harness-Addons/blob/main/game.director/skills/directing/SKILL.md) | `addons read game.director` |
| Time your own route · 自定义航线计时 | [timer](https://github.com/yuriak/DCS-Harness-Addons/blob/main/training.timer/skills/timer/SKILL.md) | `addons read training.timer` |
| Plan an SRS announcement · 无线电播报 | [srs](https://github.com/yuriak/DCS-Harness-Addons/blob/main/voice.srs/skills/srs/SKILL.md) | `addons read voice.srs` |
| Choose a dedicated Codex thread · 指定 Codex 线程 | [Codex connect](https://github.com/yuriak/DCS-Harness-Addons/blob/main/agent.codex/skills/connect/SKILL.md) | `addons read agent.codex` |
| Review Claude Code integration · 查看 Claude Code 接入 | [Claude connect](https://github.com/yuriak/DCS-Harness-Addons/blob/main/agent.claude/skills/connect/SKILL.md) | `addons read agent.claude` |
| Use a DSH project skill · DSH 项目技能 | [dcs-flight](https://github.com/yuriak/DCS-Harness-Addons/blob/main/agent.dsh/skills/dcs-flight/SKILL.md) | `addons read agent.dsh` |

## Read the selected revision · 读取本机版本

Run from Core with `sh start.sh` on WSL or `.\start.bat` in PowerShell. Start with `addons source`. A Git checkout needs `fetch` once for the official collection. A complete bundle already contains it.

```sh
sh start.sh find 复盘
sh start.sh addons read knowledge.flight
sh start.sh --args-json '{"id":"knowledge.flight","path":"README.md"}' addons read
```

`addons read` returns the first indexed skill or example and lists other paths in `data.files`. An installed snapshot takes priority. Pass `"official":true` to select the collection copy. If the two differ, inspect the source and plan before changing anything. With PowerShell, put the JSON in a UTF-8 file and use `--args-json "@request.json"`.

`find` 同时检索核心命令和扩展。用 `addons read` 读取尚未启用的指南，已安装时优先读取快照。若要比较当前扩展目录的版本，可在请求里加入 `"official":true`。使用 `examples list` 和 `examples show` 浏览已启用的内容。两份名为 connect 的技能分属不同客户端，按包名选择。

The remaining five packages expose guides or example data through the same reader. For a flight without native delivery, use [watch and the passive inbox](workflows.md#wait-for-changes). See [client coverage](verification.md) before relying on native reminders.

其余五个包提供使用说明或示例数据。普通观察只需核心。进入新局后重新核对飞机和授权，玩家接管后结束受管操作。对照[开发指南](addons.md)将常用脚本做成自己的扩展。
