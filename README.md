# DCS-Harness 2.0 · release candidate 1

[简体中文](README.zh-CN.md) · [Browse Addons](https://github.com/yuriak/DCS-Harness-Addons) · [Upgrade from 1.x](docs/migration.md) · [Authoring](docs/authoring.md) · [Addon SDK](docs/addons.md)

![DCS-Harness banner](assets/dcs-harness-banner.png)

Use a coding agent or the JSON CLI to inspect DCS World missions, compare edits, observe a running flight and coordinate optional extensions. The player chooses the scenario and retains control. Core works offline without an account, a browser, official content or an installed game. This candidate still needs supervised flights and native client checks. Pause preserves valid automation for the same flight. Takeover and stop revoke it. DCS-Harness is an independent community project unaffiliated with Eagle Dynamics.

## Start offline

Use a Core checkout with Python 3.12 or newer. Run from its root. Setup installs into the local runtime and needs access to Python packages on first install. On Windows use `setup.bat --profile offline` and `runtime\v2\venv\Scripts\python.exe`. The CLI re-enters this environment automatically.

```sh
sh setup.sh --profile offline
python3 tools/src/py/dcs_harness.py doctor
python3 tools/src/py/dcs_harness.py capabilities
python3 tools/src/py/dcs_harness.py describe catalog
python3 tools/src/py/dcs_harness.py --args-json '{"path":"copy.miz"}' mission inspect
```

Supply an existing working copy for the last command. Keep paths absolute when using a resident launched from another directory. Use JSON on stdin with `--args-json -` for private arguments. Check `ok`, individual checks and evidence timestamps. A missing optional program leaves unrelated commands available.

| Profile | What it prepares | Additional requirements |
| --- | --- | --- |
| offline | Catalog, archive and table inspection, differences, file debrief, package management | No submodules |
| author | Offline plus pydcs generation and object readback | pydcs c6e16c8 and pyproj |
| live | Offline plus resident observation and guarded actions | DCS-gRPC 9bb12cf, installed game and player-configured hook |
| full | Author and live | Both checkouts |
| development | Author and generated RPC bindings for offline regression | Both checkouts, no running game |

See [source pins](tools/upstream.json) and [dependencies](pyproject.toml). Initialize only the submodules needed by the profile in a clean checkout. Follow the [migration notes](docs/migration.md) for an uncommitted candidate. MIST and MOOSE must be loaded in the mission for their APIs to exist.

## Join a flight or start one

Start DCS and load the selected mission manually. For optional Windows automation read the separate sim.dcsctl package first. Its managed load can change server settings or restart a process. Setup reads the supplied directories. It never installs a hook, enables Eval or opens ports.

```sh
git submodule update --init third_party/dcs-grpc
sh setup.sh --profile live --dcs-install-dir "/mnt/d/DCS World" --saved-games-dir "/mnt/c/Users/PLAYER/Saved Games/DCS" --client-host 127.0.0.1
python3 tools/src/py/dcs_harness.py session attach
python3 tools/src/py/dcs_harness.py status
python3 tools/src/py/dcs_harness.py ui start
python3 tools/src/py/dcs_harness.py control takeover
python3 tools/src/py/dcs_harness.py ui stop
```

Replace paths and host with player-selected values. Check reachability, epoch, model time and actual slot before granting writes. The CLI starts a single local resident on demand. Open the returned loopback URL for the optional side panel. Closing it preserves the session. [Control and recovery](skills/operation/references/control.md) covers authorization, F10, waiting, evidence and shutdown.

## Choose the next step

- [Create or adapt a mission](docs/authoring.md). Save a new candidate, inspect a separate Mission Editor final, accept individual changes and review evidence after the flight.
- [Explore DCS-Harness Addons](https://github.com/yuriak/DCS-Harness-Addons). Fly a [timed course](https://github.com/yuriak/DCS-Harness-Addons/tree/main/training.timer), coordinate a [courier flight](https://github.com/yuriak/DCS-Harness-Addons/tree/main/game.director) or try the [offline weather tutorial](https://github.com/yuriak/DCS-Harness-Addons/tree/main/examples.weather-remix). Install only the packages you choose. Use `examples list` to find enabled guides or the [Addon SDK](docs/addons.md) to build your own.
- [Connect an Agent](skills/operation/references/connected.md). Passive waits need no bridge. Native reminders require explicit approval and the agent.codex or agent.claude package. Follow that package’s README in the player's own terminal. No model account credentials go into Core.
- [Troubleshoot](skills/operation/SKILL.md). Use `doctor` for inventory, `doctor probe` for current observation, `agent status` for delivery evidence and `control history` for uncertain writes. Keep runtime files private. Restart the resident after installation or code changes.
- [Develop and verify](docs/verification.md). Use independent evidence for simulator effects. Review [integration references](skills/integration/SKILL.md) and [changes](CHANGELOG.md).

Core is distributed under [Apache 2.0](LICENSE). Upstream components and player assets retain their own terms.
