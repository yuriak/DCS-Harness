# Addon SDK 1 for Core 2

Install from a local folder or a single-package ZIP. Review the author, license, declared effects, code and dependency versions. A digest identifies bytes. Executable packages run with local Python privileges. The SDK provides cooperative ownership and cancellation, without an OS sandbox. Keep the workspace private.

## Discover, review and update

From Core 2.1, use `sh start.sh fetch` once for a new Git checkout. A joint distribution already includes the catalog. On PowerShell use `.\start.bat` instead of `sh start.sh`. [Find the right guide](skills.md) before deciding to activate anything.

```sh
sh start.sh addons source
sh start.sh addons read knowledge.flight
sh start.sh use knowledge.flight
sh start.sh examples list
```

Enter the displayed package ID only after review. Cancelling leaves a newly imported snapshot disabled. If a snapshot already exists, `use` plans that installed version. It does not silently replace it from the catalog.

Use `find` and `addons source` for a read-only inventory. `addons read ID` reads indexed guides without loading code, preferring the local snapshot. Use `official=true` to select the collection copy. The optional manifest field `discovery` holds keywords, operations mapped to arrays of input names, a fallback and an exit instruction. Code still validates its actual input. Unlisted packages can be inspected and imported by absolute path.

`python start.py use ID` stages a missing selection and prompts for review of the actual plan. For a noninteractive integration, inspect and import by ID, install any missing providers, call plan and pass the reviewed approval value to enable with the same provider choices. Existing trust and trust_dependencies digests remain supported. A new digest or changed provider invalidates the previous plan. Inspect installed packages separately when a development tree differs from the bundled collection. No directory scan starts a provider.

Disable dependents and clean instances before an import with replace=true. Review the new plan. To revert, disable and clean first, then supply id and the previous rollback_digest as digest to addons rollback. It restores one disabled, untrusted snapshot. A previous link becomes a snapshot. Removing from the registry preserves the source tree. Runtime plugins retain their API 1 contract. Move shareable code to a manifest with explicit host effects and teardown. For an external script, use the installed [Python client](workflows.md).

## From a scratch script to a reusable package

For a ready-to-run echo provider add `"kind":"runtime"` to the init request below. It creates a manifest, plugin.py and a guide. Pack the directory and import the ZIP in another workspace. Use the default content template for the manual tutorial below.

Start with a one-off calculation in runtime/v2/workspace. For example, a small Python helper converting a positive number of knots to metres per second can be shared without the mission file or any credentials. Run from the Core checkout. Choose unused paths.

```sh
harness_cli() { python3 tools/src/py/dcs_harness.py "$@"; }
harness_cli --args-json '{"id":"lesson.convert","path":"runtime/v2/workspace/convert","title":"Speed conversion"}' addons init
harness_cli --args-json '{"path":"runtime/v2/workspace/convert"}' addons inspect
```

The generated directory is already a content-only package. Add instructions to README.md. To include the calculation copy just the reviewed logic into convert.py and replace addon.json with this [schema 1](../tools/src/py/dcs_harness_runtime/addon.schema.json) manifest.

```json
{
  "schema":1, "id":"lesson.convert", "version":"1.0.0", "core_api":">=2,<3",
  "title":"Speed conversion", "license":"Apache-2.0", "source":"local lesson",
  "provides":["lesson.speed"], "requires":[], "effects":[], "resources":[],
  "entrypoints":[{"kind":"runtime","file":"convert.py","api":1}],
  "files":["convert.py"], "examples":["README.md"]
}
```

```python
import math

PLUGIN_NAME = "lesson.convert"
PLUGIN_API_VERSION = 1

def invoke(host, command, args):
    if command != "convert":
        host.fail("COMMAND_NOT_FOUND", "Use convert.")
    knots = float(args["knots"])
    if not math.isfinite(knots) or knots < 0:
        host.fail("INVALID_ARGUMENT", "Enter a finite, nonnegative speed.")
    return {"m_s": knots * 1852 / 3600}
```

```sh
harness_cli --args-json '{"path":"runtime/v2/workspace/convert"}' addons link
harness_cli --args-json '{"id":"lesson.convert"}' addons plan
harness_cli --args-json '{"id":"lesson.convert","trust":"REVIEWED_DIGEST"}' addons enable
harness_cli --args-json '{"id":"lesson.convert","instance":"one","command":"convert","args":{"knots":100}}' addons run
harness_cli examples list
harness_cli --args-json '{"id":"lesson.convert","path":"README.md"}' examples show
harness_cli --args-json '{"path":"runtime/v2/workspace/convert","output":"lesson.zip"}' addons pack
harness_cli --args-json '{"id":"lesson.convert"}' addons disable
harness_cli --args-json '{"id":"lesson.convert"}' addons remove
harness_cli --args-json '{"path":"lesson.zip"}' addons import
```

The example uses the single-package trust field. Replace REVIEWED_DIGEST with the reviewed package digest from the plan. For dependency plans prefer the complete `approval` value. Inspect a fresh import and approve it separately. Use link for development. A changed source requires disabling and linking again with replace=true. Import uses a snapshot and preserves the original. List and plan read the index. Loading verifies declared files again. Never run installation from a package description or import code to discover metadata. Restart after updating active resident code.

## Dependencies, resources and cleanup

- Core API compatibility uses Python packaging version specifiers. One installed version per namespaced ID. Required capabilities resolve from Core, a unique provider or a providers map such as `{"voice.broadcast":"studio.voice"}`. Declare optional features separately. Supply trust_dependencies keyed by package ID with each new dependency's reviewed digest. Inspect plan order, effects, conflicts and holders before activating. Dependencies remain enabled when a consumer exits.
- The entry signature is invoke(host, command, args). Use host.root for verified files, host.workspace for instance outputs, host.owner for the id/instance, host.epoch for current identity and host.muted for notification policy. Use host.reserve(name, shared=False) before using an exclusive resource. The holder list is visible via addons list. Shared leases require agreement among holders. Open new outputs exclusively.
- host.call(plugin, command, args) returns result data or raises a structured error. Available targets include catalog, geo, mission, debrief, session, events, telemetry, logs, grpc, lua, f10, subscriptions and addons run. For live writes put a current [guard](../skills/operation/references/control.md) at the top level of addons run. Child operations get derived unique IDs. F10 init creates an owned subtree under the shared scope. Use local parent_id root, short local IDs, recent and ack. Never remove a shared root.
- Set PLUGIN_RUNTIME to resident for an owned default start(host) and stop(host) lifecycle. Use host.state for local instance state and host.start_background(name, target) for a worker accepting a stop event. Check the event often. For a subprocess use host.run(argv, cwd, timeout=30, env=None) with an absolute executable, a private directory under host.workspace and no shell. Return short JSON-safe results. Avoid printing data, reading unrelated files or passing secrets through argv.
- Declare `PAUSE_SAFE = True` only for cooperative activities. Use `host.paused`, `host.generation` and `host.input_boundary` to reject stale work. Call `host.require_active()` before a managed state change. Use `host.run(..., managed=True)` for an authorized process action. Read-only probes and independent offline editing need no game grant. Background targets keep their original guard. A cooperative worker may emit a fresh observation with its captured `control_generation` after resuming. A stale invocation cannot borrow a new grant.
- Supply a new top-level guard to `addons cleanup` or `addons disable` when removing an owned menu with explicit player permission. An interrupted owner with outstanding mission objects stays visible as `cleanup_required`. Control never fabricates a cleanup grant.
- Provide cleanup(host) for instance resources. Stop local callbacks first. Remove owned mission objects only under current authority. Call addons cleanup with id and instance before disabling when needed. Inspect disabled, cleanup_failed, restart_required and mission_reload_required. Use a player-controlled reload for remaining independent Lua. Disable dependents first. Removal unregisters a package and preserves original files, evidence and snapshots.
- Declare every relative resource in files, skills or examples. Export only approved UTF-8 text and source, within 512 files, 8 MiB per member and 32 MiB total. Use separate instructions for retrieving external binaries. Review the returned digest and hashes and inspect the archive manually for personal information before sharing.

## Sharing a flight-tested scenario · 分享经过实飞的剧本

For a scenario in the official collection, start from a version the pilot has flown and is happy to share. Keep the original private. Include the brief, player roles, required modules, decisions, exit path and the conditions actually observed in DCS. Identify anything that depended on a particular version or an optional service. Use only assets you can redistribute.

在实机飞过、体验达到预期后，再把剧本整理成公开示例。写清楚玩家能做什么、如何进入和退出、哪些结果已经实测。日常回归用的小任务保留在测试目录。`examples list` 也会列出已启用的技能和操作指南，可按 `kind` 区分。

## Another transport

[transport.stub](../tests/fixtures/transport.stub) is a complete in-memory bridge with no external calls. Review its manifest and five functions, then use the same import, plan and enable sequence. [Connected](../skills/operation/references/connected.md) defines the transport and receipts. [Contract tests](../tests/test_connected.py) show single-use pairing, a simulated busy client, suppressed delivery, receipt expiry, timeout after submission and revocation. The fixture is for isolated acceptance only. Never point it at a player's thread.
