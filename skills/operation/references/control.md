# Session and write control · 接管与恢复

Run from Core. In the following shell examples define a convenience function once.

```sh
harness_cli() { python3 tools/src/py/dcs_harness.py "$@"; }
harness_cli doctor
harness_cli session attach
harness_cli session status
harness_cli grpc call HookService GetPaused
```

Attach reads the session twice around live observations. An optional request such as `{"units":["TestFlight-1"],"libraries":["mist"],"expect":{"theatre":"Caucasus"}}` checks prerequisites. Use only the names actually required. Monitor refresh retains these criteria. Unreachable, unknown identity, missing facts or a changed mission require a new check. The profile name is configuration. A session ID cannot establish the exact loaded file, a process epoch or player occupancy. Inspect occupied_units and any missing coalition observations. The process marker is a hash of the current log mirror path. Compare the mission basename, slot, log evidence and Mission Editor handoff independently. Check readiness and simulation pause independently. A false paused value and an empty clients array are valid successful responses.

The Mission Editor may expose `tempMission.miz` instead of the original name. Keep the observed value. Cross-check the epoch, theatre, selected slot, actual group and unit ID. If an action requires a specific file, leave it blocked until the approved identity is established. Continue independent read-only work when appropriate.

## Grant control explicitly

Only with player authorization, replace the four sample values from attach and run resume. Read the **new** generation from that response. Include workspace_id, resident_instance_id, session_epoch, generation and a unique operation_id in guard on each Lua call, modifying or unknown RPC, and F10 menu or message write. Add an exact unit name when relevant. Replace these placeholders. Never hardcode generation 2.

```sh
harness_cli --args-json '{"session_epoch":"42","generation":1,"workspace_id":"HERE","resident_instance_id":"CURRENT"}' control resume
harness_cli --args-json '{"scope":"group","group_name":"TestFlight","guard":{"session_epoch":"42","generation":2,"workspace_id":"HERE","resident_instance_id":"CURRENT","operation_id":"menu-001","ttl_ms":15000}}' control install
harness_cli f10 status
harness_cli control history
```

Check F10 → Other → DCS-Harness → Player control in the chosen group. Mute, Pause, Takeover and Stop are also available through CLI and the local panel. The F10 path requires the live event collector. Keep CLI accessible. The CLI can always request takeover without a fresh guard. Mute suppresses managed reminders. Pause suspends managed automation independently of simulator pause. Takeover or stop invalidates work, interrupts waits and revokes bindings. None can retract a submitted native operation or stop arbitrary standalone code.

```sh
harness_cli --backend server control takeover
harness_cli control status
harness_cli agent status
harness_cli addons list
harness_cli control history
```

Inspect in_flight, residuals and the effective mode. A missing response is unconfirmed. Use another local control path and re-observe. In an emergency end independent games from their local menus or reload the mission manually. The user retains the game and client processes. After takeover or stop, inspect the remaining owners, attach again and obtain explicit permission before granting a new generation. Review and restart each revoked instance separately. A previous grant never survives a restart. Avoid issuing another operation to diagnose an unknown write.

## Pause automation · 暂停自动化

`control mute` suppresses managed reminders. Pass `{"muted":false}` to unmute. Writes remain possible while muted. `control pause` closes the current write generation, interrupts waits, invalidates outstanding pairing tickets and preserves eligible owners, menus, subscriptions and leases. The simulator, outstanding RPCs and independent Lua may keep running. Pairing TTLs continue. Read `control status` and `agent status` for the current state.

For a soft resume, confirm the original mission, units, capabilities and four **current** identity fields from the paused state. Send them to `control resume` using the grant example. Only a previously authorized paused session can resume from the panel. A paused observer returns to observation. Check `transition.restored`, reconnect expired bindings and inspect `transition.addons.review` for owners needing cleanup or restart. Old actions, reminders and invitations are never replayed. Use the returned generation and a fresh operation ID for each new action.

静音只影响提醒。暂停自动化不会暂停 DCS 模拟。暂停前授权仍有效时可从当前页面继续，或由 CLI 使用最新四项身份字段恢复。不要重用旧页面、旧邀请、旧操作号或旧 guard。接管或停止后先查历史与残留。局内清理需要玩家另行授权。独立计时脚本可由玩家选择 End challenge，必要时重载任务。

## Wait and verify

```sh
harness_cli --args-json '{"session_epoch":"42","after_id":0,"limit":10,"wait_id":"watch-1","timeout":30}' events wait
harness_cli --args-json '{"wait_id":"watch-1"}' events cancel
harness_cli --args-json '{"operation_id":"launch-1","evidence_refs":["sample-83","event-98"]}' control evidence
```

Cancel from another terminal. Wait returns existing records first, then new arrivals in ledger insertion order. Keep a separate after_id per consumer and filter. A late source event can have an earlier model timestamp. Deduplicate by epoch and local record ID. Wait reasons include events, timeout, gap, disconnected, cancelled and session_changed. A cursor beyond available history requires recovery from a fresh page. A disconnected collector may have missed upstream events. The resident wait is bounded at 240 wall seconds inside the 305-second client timeout. Use [subscriptions and inbox](connected.md) for F10 and callback waits.

The journal records intent before dispatch. A reply proves acceptance only. Evidence references are operator reports. Preserve the source observation. Inspect the current epoch with control history or supply a historical session_epoch explicitly. These abbreviated JSON examples illustrate separate outcomes.

```jsonl
{"ok":true,"data":{"accepted":true,"operation_id":"launch-1","effect":"unverified","checked_at":100,"evidence_refs":[]},"meta":{"source":"grpc","session_epoch":"42"}}
{"ok":false,"error":{"code":"CAPABILITY_UNAVAILABLE","sent":false,"retry_safe":false,"message":"Install the required profile."}}
{"ok":false,"error":{"code":"EFFECT_UNKNOWN","sent":"unknown","retry_safe":false,"details":{"operation_id":"launch-1"}}}
```

## Normal exit

Export selected facts first. While still authorized, stop each owned activity and remove only the [F10 registrations](f10.md#menus-interruption-and-cleanup) you own. Recheck the result. Use `control stop` for revocation, then inspect `control status` and `control history`. An existing takeover takes precedence over cleanup. Do not reacquire control automatically. Check the current instance using `--backend server resident info` before shutdown.

## Optional panel and service exit

```sh
harness_cli ui start
harness_cli ui status
harness_cli ui stop
harness_cli --backend server --args-json '{"resident_instance_id":"CURRENT"}' resident shutdown
```

Open the returned 127.0.0.1 URL in the same host environment. Local authorization lasts 30 minutes. Starting again invalidates older pages. Keep runtime/v2/server.json private. API 2 accepts only the local Host. Native calls to /invoke require X-Harness-Key. Browser actions use separate same-origin, short-lived authorization. No LAN exposure or port forwarding is needed. Closing a tab or stopping UI preserves resident state. Shutdown affects every client in this workspace. Coordinate cleanup first. For foreground service use `harness_cli --port 0 serve` and Ctrl+C after cleanup.

## 2.1 freshness and change feed

A session status read shows cached facts and age. Refresh explicitly rechecks the previous selection. Attaching with no criteria preserves an existing attachment's checks. A different occupied slot, mission or required identity can revoke the grant. Verify that active, reachable, generation, resident and actual unit still match. Supply guard.unit and guard.unit_id together when identity matters. A watch cursor is scoped to selection, generation, epoch and resident. Cancel by wait_id. Never carry the prior decision forward across a gap. [Examples and limits](../../../docs/workflows.md) include simulation deadlines and sample edges.

If a panel expires, use `--backend server control takeover` from the confirmed workspace for urgent revocation. Run `ui start` and reopen the returned URL to renew. Older tabs lose access. End independent scripts using the exit action stated by their provider.
