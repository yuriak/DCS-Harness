# DCS-Harness

![DCS-Harness](assets/dcs-harness-banner.png)

<p align="center">
  <a href="README.zh-CN.md">简体中文</a> ·
  <a href="#start-offline">Quick start</a> ·
  <a href="https://github.com/yuriak/DCS-Harness-Addons">Official Addons</a> ·
  <a href="docs/workflows.md">Python &amp; CLI</a> ·
  <a href="docs/skills.md">Agent skills</a>
</p>

**Build a DCS World mission, follow the flight, and bring back a debrief.** Give your coding agent a `.miz` file or use the command line yourself. DCS-Harness reads the mission, checks changes against the original and connects to DCS when you choose to fly.

[2.1.0rc1](CHANGELOG.md) · Python 3.12 · Windows and WSL · [Apache 2.0](LICENSE)

## What would you like to fly?

| Start with | A request you can give your agent | What you get |
| --- | --- | --- |
| [An existing mission](docs/authoring.md) | “Where can a second pilot join? How long is the first leg?” | Player and Client slots, route estimates and conditions that can delay a group |
| [A new idea](docs/workflows.md#first-useful-change) | “Give us two A-10C slots. Move the start to 06:00 for the second flight.” | Two multiplayer slots and a checked copy with a new start time |
| [A live flight](#join-a-flight) | “Watch my flight. Tell me after landing when I touched down.” | A session timeline, sampled aircraft state and a review of any gaps |
| [A debrief](docs/workflows.md#finish) | “Which parts of our plan did we actually fly?” | A handoff with a timeline, decisions and open questions |

Core handles the files, connection, evidence and control. Your agent decides how to help. [DCS-Harness Addons](https://github.com/yuriak/DCS-Harness-Addons) supplies optional activities, role guides and adapters.

## Start offline

Use a **2.1 checkout** or an unpacked joint distribution. Install Python 3.12 and provide internet access for the first setup or a [local wheel cache](docs/dependencies.md). You can leave DCS closed. No agent account is required.

For Git, clone Core once. If you have the joint ZIP, open a terminal in its extracted folder and skip this block. GitHub’s automatic source ZIP omits submodules. If `start.py` is missing, select a 2.1 revision first.

```sh
git clone https://github.com/yuriak/DCS-Harness.git
cd DCS-Harness
```

| From the Core folder | Windows PowerShell | WSL |
| --- | --- | --- |
| Get the matching Addons **for Git only** | `.\start.bat fetch` | `sh start.sh fetch` |
| Prepare the offline tools | `.\start.bat setup --profile offline` | `sh start.sh setup --profile offline` |
| Check the installation | `.\start.bat doctor` | `sh start.sh doctor` |
| Read a flight design guide | `.\start.bat addons read knowledge.flight` | `sh start.sh addons read knowledge.flight` |

Look for `offline_ready` in the doctor result. You can also double-click **start.bat** or run **`sh start.sh`** without arguments for the menu. Keep Windows and WSL installations in separate folders.

### Inspect your first mission

Place a copy named `flight.miz` in the Core folder. Save the following as `request.json` next to it.

```json
{"path":"flight.miz","limit":5}
```

Run `.\start.bat --args-json "@request.json" mission overview` in PowerShell or `sh start.sh --args-json @request.json mission overview` in WSL. Check `data.slots`, `data.groups` and the source `digest`. Route times are estimates. The original file stays untouched.

**No mission yet?** Try the [two-aircraft Python walkthrough](docs/workflows.md#first-useful-change) with the `author` profile. For activities, start with `addons source` and `addons read ID`. Use `use ID` only after reviewing the package. Enabling executable code gives it your local user privileges.

## Join a flight

Use `doctor paths` to locate the game and Saved Games profile. Prepare [live or full](docs/workflows.md#setup) with the player’s DCS-gRPC installation and a reachable client address. Setup leaves the hook, Eval setting and firewall under player control.

With the player in the cockpit, run the following from WSL. On Windows replace `sh start.sh` with `.\start.bat`.

```sh
sh start.sh session attach
sh start.sh session status
sh start.sh ui start
```

Check the current mission, occupied aircraft and simulation clock. Open the local URL returned by `ui start`. Observation needs no write grant. A player can pause automation or take over from the panel.

> **Take over immediately** with `.\start.bat --backend server control takeover` or `sh start.sh --backend server control takeover` in the active workspace. DCS keeps running. Independent mission scripts may continue. See [cleanup and recovery](skills/operation/references/control.md).

## Keep going

- [Follow a change and review a flight](docs/workflows.md) · [Mission editing and handoff](docs/authoring.md) · [Passive inbox and optional clients](skills/operation/references/connected.md)
- [Choose an agent skill](docs/skills.md) · [Build an Addon](docs/addons.md) · [DCS integration references](skills/integration/references/task-index.md)
- [Upgrade or roll back](docs/migration.md) · [Dependencies](docs/dependencies.md) · [Verification and limitations](docs/verification.md)

DCS-Harness is an independent community project unaffiliated with Eagle Dynamics. Third-party software and player assets retain their own licenses.
