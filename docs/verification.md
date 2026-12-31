# Verification scope · 验证范围

The 2.1.0rc1 checks below describe specific environments. The refreshed 12-package catalog also passed a clean WSL setup, offline regression, package round trips and the mission handoff walkthrough. Live observations used the earlier candidate.

| Layer | Observed | Still requires separate verification |
| --- | --- | --- |
| Offline Core | 278 tests passed on each of Windows 10 and WSL2 with Python 3.12. The 30 telemetry reruns overlap that suite. | New versions, environments and player files |
| External tools | 51 offline cases with selected WSL installations of Agentic, Aigle, Sortie and DMS | Other versions and player recordings |
| Web panel | Chromium desktop and mobile viewports with simulated responses and an isolated resident | Live state changes and controls during a flight |
| DCS | One seven-minute read-only Su-27 flight on WSL with DCS-gRPC 0.8.1 | Game writes, package-specific behavior, other modules and exact file identity |
| Agent clients | A local Codex 0.180.0 App Server with a temporary signed-out thread. Claude Code and DSH were excluded. | Signed-in delivery and live reminders |

本轮实机只覆盖单局观察。不能据此判定扩展已通过实飞。离线测试、模拟响应和实机观察分别记录。两个平台跑的是同一套核心测试。

## Repeat the offline checks

Start with a fresh Core copy and a reviewed matching Addons tree.
Use Python 3.12, the [selected sources](../tools/upstream.json) and
[local dependencies](dependencies.md). Prepare Lua 5.1 for the separate
timer fixture. The commands below use WSL and require no game or account.

```sh
sh start.sh fetch development  # Git checkout only
sh start.sh setup --profile development
PY=runtime/v2/venv/bin/python
ADDONS=addons
"$PY" tools/verify.py --exclude-client claude --exclude-client dsh --suite all-offline --addons "$ADDONS" --list
"$PY" tools/verify.py --exclude-client claude --exclude-client dsh --suite offline
"$PY" tools/verify.py --exclude-client claude --exclude-client dsh --suite adapters --addons "$ADDONS"
"$PY" tools/verify.py --exclude-client claude --exclude-client dsh --suite all-offline --addons "$ADDONS" --config /tmp/interop.local.json --output /tmp/dcs-first-review
```

Use a new evidence path per attempt. Keep the first manifest and logs, including the repeated telemetry group. The default evidence location is runtime/v2/verification. The adapters group loads trusted test code and fake endpoints. It checks the package catalog against actual exports and runs a POSIX private socket fixture with websockets 15.0.1. A missing suite or zero discovered tests is a failure. Review the supplied tree before selecting it. The real offline interop group needs separate upstream installations, an authorized ACMI copy and a local file based on tests/interop.example.json in the Addons tree. Without them A19 is blocked. Exit 0 indicates successful selected automated groups, 1 failure, 2 blocked. A group result cannot stand in for an independent case or a real client.

## Panel checks

Core serves the source files in [web](../tools/src/py/dcs_harness_runtime/web) directly as static version 2. To build separately, copy index.html, panel.css and panel.js together without substitution. Only the resident injects a fresh panel token. The client checks API 2 and discards the cursor after connection failure. No JavaScript dependencies are needed for players.

For a local acceptance run with Playwright and Chromium already available, use `"$PY" tests/browser_panel.py`. The first pass uses sanitized routed responses. The second opens two tabs on an isolated resident with simulated RPC. Set PANEL_EVIDENCE to an existing private directory to capture both viewport sizes. Also compare the real panel with CLI on a separate supervised flight. Check no-connection, two bindings, suppressed delivery, unverified write, owner conflict and changed file fields at 390×844 and 1440×900. Confirm revoked pages cannot act, takeover remains visible, and service loss prevents resume. With no browser, exercise the loopback API tests and use session status, agent status, addons list, control history and mission diff from CLI. Browser behavior remains unverified in that case.

Keep native clients, simulator flights, Windows profiles and private missions outside the automated groups. Record versions, clocks, first observations, manual interventions, remaining objects and evidence gaps. Never share raw credentials, conversations or player files.

Record the actual environment with `"$PY" -m pip freeze` in private evidence. Review local paths before sharing. See the [direct dependency decisions](dependencies.md).

## Joint delivery

Work from a clean pair with initialized pydcs and dcs-grpc sources. Run `python3 tools/build_distribution.py dist/DCS-Harness.zip` from the Core root. It records the two revisions, exact upstream pins and component SHA-256 digests in distribution.json, retains upstream licenses and writes a companion checksum. A changed tree requires `--working-tree`, which labels a local draft and includes non-ignored additions. Inspect drafts before sharing. Never publish private paths, user credentials, generated missions or player evidence. Verify the downloaded checksum through a trusted channel. Unpack into a new folder. Run setup there without Git.

The verification report records client exclusions. For automatic adapter
discovery use a clean pinned submodule. Pass `--addons addons` explicitly in
a joint distribution or for a reviewed local development copy.
