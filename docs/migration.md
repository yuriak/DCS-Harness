# 1.x → 2.0 migration · 迁移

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

## Source preparation

For a clean checkout containing the committed 2.0 gitlink use `git submodule update --init third_party/pydcs third_party/dcs-grpc` for the development or full profile. Before the gitlink is committed, a recursive update against 1.x can restore e20f328. In a fresh copy initialize only missing submodules, check `git -C third_party/pydcs status --short` and preserve any local work. On a clean checkout select the exact candidate with the commands below. Skip this step when already at that revision.

```sh
git -C third_party/pydcs fetch origin c6e16c862faf8063daff190a2495f3d3f60ad11e
git -C third_party/pydcs switch --detach c6e16c862faf8063daff190a2495f3d3f60ad11e
sh setup.sh --profile author
python3 tools/src/py/dcs_harness.py --backend direct doctor
```

Setup does not import the legacy environment. Choose one OS to own the venv and resident. From WSL supply mounted paths to setup. Use --windows-profile, --windows-share and --local-share for explicit host mapping metadata when needed. These values never grant permission to restart DCS or change a profile. A successful live setup preserves an existing v2 client host unless overridden. Restart the resident after changing code, bindings or configuration.

## Exit and rollback

Check owners with addons list. End standalone Lua through its own control, clean each instance while authorized, disconnect bridges and disable packages in reverse dependency order. Use control takeover immediately for emergencies. Check outstanding operations and retained menus before resuming or reloading. Stop UI and resident as documented in [control](../skills/operation/references/control.md). Use the previous checkout with its original interpreter and config for rollback. Keep v2 evidence and approved copies separately. Do not delete runtime trees, player assets, external tools or account configuration during migration.

中文操作要点：在新工作区准备所需模块，旧版工作区保留作回退。当前未提交候选的 pydcs 指针只存在于工作树，递归更新可能切回旧版。先确认没有用户修改，再按上面的命令选择版本。安装器不自动迁移旧配置。手工确认端点、映射和已有任务，按需复制已审核的脚本与笔记。切换前先停止旧写入方。回退时先接管并核对残留，关闭新驻留进程，再回到原工作区。不要复制密钥或合并不同局的证据。
