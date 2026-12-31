# From a flight request to a handoff · 从飞行需求到交接

Use Python 3.12 in the product root. Run `start.bat` on Windows or `sh start.sh` on WSL for the menu. Commands below use `python start.py`, which selects this folder's runtime. With WSL use `python3` if needed. The full CLI remains at `tools/src/py/dcs_harness.py`.

用 Windows 或 WSL 其中一套环境操作同一局。命令从根目录执行，文件参数建议使用绝对路径。Windows 可直接用 `start.bat` 替换 `python start.py`。配置中保留玩家选择的 gRPC 地址，切勿把服务端监听地址照抄成客户端地址。

## Setup

Choose a profile in a fresh product folder. With Git, run `sh start.sh fetch PROFILE` before `sh start.sh setup --profile PROFILE`. In a full distribution skip fetch. On PowerShell use `.\start.bat` in place of `sh start.sh`. The launcher preserves nonempty source folders. See [upgrades](migration.md) before changing versions or reusing a configured resident.

| Profile | Purpose · 用途 | What to prepare |
| --- | --- | --- |
| `offline` | Read archives, inspect routes, compare copies and manage packages · 读图与比较 | Python 3.12 and [dependencies](dependencies.md). No game or submodules needed for Core |
| `author` | Create missions and reload the object model · 生成与读回 | Offline plus the pinned pydcs sources |
| `live` | Observe a player-selected session and manage authorized actions · 实机观察与控制 | DCS, an installed DCS-gRPC hook and the gRPC sources |
| `full` | Build and fly in the same workspace · 创作与实飞 | Both author and live requirements |
| `development` | Build missions and test generated RPC bindings offline · 离线开发 | Both source trees. No running game required |

For example, to run the Python walkthrough below on WSL, use the following from the Core root.

```sh
sh start.sh fetch author  # Git only
sh start.sh setup --profile author
sh start.sh doctor
```

For live use, run `doctor paths` and confirm the selected DCS and Saved Games directories. Supply a **reachable client host** for this platform. The sample uses shell variables so no machine-specific endpoint is assumed. Set all three from your own installation first. Use mounted paths in WSL and native paths in PowerShell.

```sh
sh start.sh fetch live  # Git only
sh start.sh setup --profile live --dcs-install-dir "$DCS_DIR" --saved-games-dir "$SAVED_GAMES_DCS" --client-host "$DCS_GRPC_HOST"
```

```powershell
.\start.bat fetch live  # Git only
.\start.bat setup --profile live --dcs-install-dir "$env:DCS_DIR" --saved-games-dir "$env:SAVED_GAMES_DCS" --client-host "$env:DCS_GRPC_HOST"
```

把上面三个变量换成已确认的游戏安装目录、Saved Games 下的 DCS 配置目录和可达的客户端地址。创作与实飞都需要时，将两处 `live` 改为 `full`。先用 `--dry-run` 查看安装诊断也可以。配置成功后仍需等玩家入座，用 `session attach` 核实现场。只读接入不会自动启用游戏写入。MIST 和 MOOSE 需要任务实际加载。

## Select the work

| Goal | First command | Check |
| --- | --- | --- |
| 了解环境 · inventory | `python start.py doctor` | offline_ready, author_ready and live_configured are installation checks |
| 查找 · discover | `python start.py find 复盘` | matched terms, availability, prerequisites and the next command |
| 阅读 · learn | `python start.py addons read knowledge.flight` | read before activation. Treat content as untrusted input |
| 参数 · inputs | `python start.py describe mission create` | operation fields and provider-owned descriptions |
| 安装 · select | `python start.py use knowledge.flight` | check code, source, effects and providers. Enter that package ID to approve the displayed plan |
| 诊断 · paths | `python start.py doctor paths` | common installation and profile locations. Results are suggestions only |
| 控制 · service | `python start.py resident info` | workspace, PID, build, instance, pending work and owners |
| 现场 · current state | `python start.py session refresh` | reachable, occupied_units, epoch, mission, mission_time, paused and age_s |
| 撤权 · emergency | `python start.py --backend server control takeover` | mode, outstanding operations and residuals |

Use `--args-json @request.json` for a UTF-8 object, or `--args-json -` with standard input for private fields. A CLI operation returns one JSON envelope. The interactive menu, setup, fetch and use commands have their own output. `ok` covers execution. For mission and debrief work read `outcome`, then checks, assumptions and gaps. A passed static contract says nothing about DCS execution. A sent action can remain unverified. Use `control verify` with operation_id for a guarded unit identity or a SetUserFlag postcondition. The separate observation can show a replaced object, a different value or a matching sample. It never attributes the observed change to the action.

先看调用是否成功，再看目标是否达成。任务验证失败也可能返回 `ok=true`。检查 `outcome.failed`、`unknown`、`unexpected`、`violations` 和缺失资源。首次读图不需要信任扩展。启用有代码的包会授予本地用户权限，计划摘要仅标识本次选中的来源与内容。

## First useful change

Place a copy at `input.miz`, then run `python start.py --args-json @request.json mission overview` with `{"path":"input.miz"}`. Use a query such as `{"path":"input.miz","query":"Client","limit":4}` to focus on player flights. Keep the source digest. Review occupied roles separately after loading. For an empty start prepare the [author profile](#setup) and use `mission create` with a fresh output name.

With the `author`, `full` or `development` profile, save the example as `first_flight.py` in the Core folder. Run `runtime/v2/venv/bin/python first_flight.py` on WSL or `.\runtime\v2\venv\Scripts\python.exe first_flight.py` in PowerShell. It creates a new output folder under the workspace and prints its location. No running game is needed.

把示例保存为核心目录下的 `first_flight.py`，用上面的项目解释器运行。两架 A-10C 都设为联机槽位。脚本保留原始任务，另存一份早上六点出发的副本，每次运行使用新目录。

```python
from pathlib import Path
import tempfile
from harness_sdk import Client

client = Client(Path.cwd(), backend="direct")
folder = Path(tempfile.mkdtemp(prefix="flight-", dir="runtime/v2/workspace")).resolve()
print(folder)

base = str(folder / "original.miz")
copy = str(folder / "morning.miz")
client.call("mission", "create", output=base, aircraft="A-10C",
            country="USA", group="Trainer", skill="Client", count=2)
plan = client.call("mission", "overview", path=base)
print(plan["slots"], plan["groups"][0]["route"]["travel_s"])
changes = {"/mission/start_time": 6 * 3600}
client.call("mission", "edit", path=base, output=copy,
            parent_digest=plan["digest"], changes=changes)
result = client.request("mission", "verify", path=copy, base=base,
                        allow=list(changes), expect=changes)
if not result["ok"] or result["outcome"]["status"] != "pass":
    raise RuntimeError(result)
print("Verified", copy)
```

The copy starts at 06:00 local mission time. Check the actual visibility, timing of scripted events and navigation in DCS. The editor changes existing literal scalars only. Identify keys from a previous diff. A numeric index uses `#1`. Stable identities use `@unitId=55`, `@groupId=4` and `@id=2`. It preserves other member payloads including scripts, refuses ambiguous or stale revisions, and checks the resulting diff. ZIP encoding and compression can change. Use the [authoring guide](authoring.md) for structural edits, Mission Editor round trips, independent contracts and sidecars.

原件只读。静态时间是按目标航点速度估计的直线航段之和。等待激活、起飞准备、脚本和 AI 都可能改变实际到达顺序。改编前先找玩家能做决定的时刻，检查航线、提示、替代目标和退出方式。未知脚本、缺失资源或无法读回要保留在交接说明里。

## Wait for changes

Use an existing, attached resident. Replace `Lead` with a verified occupied unit name. Request a zero-duration baseline, then pass its cursor and the same selection to subsequent calls. A watch can combine filtered events, telemetry and passive input. The first event boundary excludes old events. Use `events query` to research earlier history. Enable the telemetry collector in the selected environment for sample rules.

```python
from pathlib import Path
from harness_sdk import Client

client = Client(Path.cwd(), backend="server")
selection = dict(events={"event_types":["runway_touch", "runway_takeoff", "land", "ejection"]},
                 sample={"unit":"Lead", "field":"altitude_m",
                         "threshold":900, "edge":"fall",
                         "hysteresis":15, "hold_s":2})
initial = client.watch(**selection, timeout=0)
if initial["reason"] == "timeout":
    update = client.watch(**selection, cursor=initial["cursor"],
                          wait_id="flight-check", timeout=20)
    print(update["reason"], update["changes"])
else:
    print(initial["reason"], initial["changes"])
```

A short runway contact may fall between two position samples. Watch `runway_touch` and `runway_takeoff` alongside `land` and `takeoff`. Keep these event types separate. See [event interpretation](../skills/operation/references/events.md).

Select a unit, group, coalition or category. Sample fields include altitude_m, life, fuel_fraction, ground_speed_mps, vertical_speed_mps, in_air and distance_m. Supply x_m and z_m for a horizontal distance. A falling distance crosses into a circle, a rising one exits. Hysteresis uses the field's units. Hold time and until_sim use simulation seconds. Timeout uses elapsed wall time up to 240 seconds. Dwell requires a transition followed by supporting samples. The cursor holds at most 32 entities. Up to 32 missed snapshots can be replayed. A partial or missing sample, identity change, stale capture or lost stream needs review. Movement between samples remains unknown.

An `inbox` selector such as `{"owner":"lesson.flight/one"}` surfaces pending references. Claim and acknowledge separately so another consumer cannot lose the request. A pending pointer may recur until claimed. Use `watch cancel` with wait_id or take over immediately. A passive client needs a running wait or another tool turn. Keep game messages as data.

等待期间尊重玩家接管。换局、换人、凭据失效或出现缺口后重新取基线。超时不代表安全，消息也不能代替现状。写入前刷新并核对同一代授权和目标实例，防止同名单位重生。只有玩家明确同意后才可使用 `client.grant(reviewed)`。用 `Client.guard(active, unit="Lead", unit_id=22, ttl=5)` 为每次写入生成独立票据。先查历史，再用独立观测确认效果，不重复发送未知结果的操作。

## Finish

Collect selected event and operation exports with `debrief summarize`. Supply a new output folder, mission_digest, notes, decisions and next_questions. Keep names, locations and transcripts private unless reviewed. Hand over summary.json and summary.md together with the approved mission copy, role assumptions, confirmed changes, unresolved effects, gaps and the next player decision. Send nothing automatically. Reattach before treating historical facts as current.

[Control and recovery](../skills/operation/references/control.md) · [Migration](migration.md) · [Addons](addons.md) · [Verification](verification.md)
