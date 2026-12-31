# 1.x → 2.0 → 2.1 migration · 迁移

Use a separate Core checkout for rollback. Keep any local edits and all user files. Stop the previous writer before connecting another one to DCS. A local lock protects one checkout on one host. It cannot coordinate another checkout, a native Windows writer alongside WSL, or a separate mission script.

| 1.x | 2.0 | What to keep |
| --- | --- | --- |
| One full setup and five submodules | Select offline, author, live, full or development | Original installation, submodules and old venv |
| config/environment.yaml | runtime/v2/environment.yaml from live/full | Reenter the chosen client host and paths. Preserve the original YAML |
| runtime/venv, generated, server.json | Corresponding directories and state under runtime/v2 | Rebuild bindings. Never transfer endpoint keys |
| runtime/workspace, plugins, memory | New empty equivalents under runtime/v2 | Copy only reviewed scripts and selected historical notes |
| Events, telemetry, log mirrors | Fresh per-session or process data under runtime/v2 | Archive existing evidence in place. Never merge ledgers |
| Static plugin inspection by import | Static local metadata, syntax validation and Addon manifests | Review scratch code before explicit invocation |
| Direct online commands and implicit retry | Single resident, fresh attach, explicit control and write guard | Discard old IDs and credentials |
| Built-in director instructions | Optional game.director package | Discover its skill through examples list |
| Older pydcs and tolerant workarounds | Pinned c6e16c8, literal data inspection plus isolated object readback | Preserve original .miz, compare newly named copies |

## 2.0 to 2.1

The public Core API remains 2 and the Addon manifest remains 1. Prepare a new folder for a reversible migration. Stop the old writer with its original CLI before changing the live connection. The 2.1 CLI rejects a resident from another build. An older source tree may keep its own installed snapshots. Do not transplant the runtime registry or active grants. Recheck each executable package and reattach to the actual mission.

Use `sh start.sh fetch author` or `start.bat fetch author` in a Git checkout to initialize missing Addons and pydcs. Use development to include the RPC sources too. Fetch preserves nonempty directories. Inspect `git status`, `git -C addons status` and `addons source` before updating a clean checkout with `git pull --ff-only` and `git submodule update --init -- addons`. A release bundle already contains its sources. Unpack a new one alongside the previous version. Re-run setup with the desired profile after changing versions.

A legacy sibling or .local copy remains a fallback. Select a development source explicitly with DCS_HARNESS_ADDONS, an absolute path to its catalog folder. Restart the resident for environment changes. A different source never replaces installed snapshots automatically. Preserve local developments on their own branch.

Setup does not import the legacy environment. Choose one OS to own the venv and resident. From WSL supply mounted paths to setup. Use --windows-profile, --windows-share and --local-share for explicit host mapping metadata when needed. These values never grant permission to restart DCS or change a profile. A successful live setup preserves an existing v2 client host unless overridden. Restart the resident after changing code, bindings or configuration.

## Exit and rollback

Check owners with addons list. End standalone Lua through its own control, clean each instance while authorized, disconnect bridges and disable packages in reverse dependency order. Use control takeover immediately for emergencies. Check outstanding operations and retained menus before resuming or reloading. Stop UI and resident as documented in [control](../skills/operation/references/control.md). Use the previous checkout with its original interpreter and config for rollback. Keep v2 evidence and approved copies separately. Do not delete runtime trees, player assets, external tools or account configuration during migration.

The 2.1 collection retires `examples.weather-remix`. An existing snapshot remains local. Review and disable it if no longer needed. For custom flights see the [skill index](skills.md). The original mission builders are kept only as test inputs under `addons/tests/fixtures/`.

中文操作要点请见[双语工作流](workflows.md)。新目录安装并保留旧目录，以便回退。Windows 与 WSL 使用各自的环境。切换前用旧版入口停止旧写入方。保留原始任务、历史档案和外置扩展，按需复制已审核的脚本与笔记。回退前先接管并核对残留，关闭新驻留进程。不要迁移活动授权、密钥或合并不同局的证据。
