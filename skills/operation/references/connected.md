# Connected and Passive inboxes

Use the player's interactive client. Without an enabled bridge the exact same
subscriptions work in Passive. No process starts a model on the player's behalf.
A wait can return a batch in the current turn. It cannot start another turn.

## Quick start

Run these from Core. Replace 42 with the current session epoch from attach.
The examples use a fresh local instance. This flow needs no model account.

~~~sh
python tools/src/py/dcs_harness.py session attach
python tools/src/py/dcs_harness.py --args-json '{"session_epoch":"42","owner":"practice.lesson/r1","source":"emit","filter":{"action":"finish"}}' subscriptions add
python tools/src/py/dcs_harness.py --args-json '{"session_epoch":"42","owner":"practice.lesson/r1","action":"finish","data":{"seconds":12.4}}' subscriptions emit
python tools/src/py/dcs_harness.py --args-json '{"session_epoch":"42","owner":"practice.lesson/r1","timeout_s":10,"limit":1}' inbox wait
python tools/src/py/dcs_harness.py --args-json '{"delivery_id":"REPLACE","lease_generation":1,"receipt":"handled"}' inbox ack
~~~

Use `inbox list` for history and `inbox claim` for immediate atomic pickup.
Wait also claims. Repeat ack with the same lease generation to retrieve the
same receipt. A lease lasts 20 s unless overridden with `lease_s` (1–120).
After expiry reclaim before acknowledging. `receipt` accepts handled, ignored,
expired or human. An optional operation_id links to independent control evidence.
`inbox cancel` interrupts waits for the chosen binding, or Passive by default.
Use `subscriptions list` to inspect match count and read cursor. The inbox
cursor is the first outstanding source ID within the filtered results. Keep
independent cursors per subscription. Replay gaps with the source ledger.
F10 acknowledgements belong to the menu owner, separately from inbox receipts.

## Five trigger recipes

Each line is one argument object for `subscriptions add`. Supply an actual
owner and epoch. A game.director instance must have installed its menu first.
The F10 filter is local to that owner. Hardware group IDs can use scope_id.

~~~jsonl
{"owner":"practice.lesson/r1","session_epoch":"42","source":"events","filter":{"event_type":["hit","kill"],"since":120,"min_id":33},"cursor":{"after_id":32}}
{"owner":"game.director/default","session_epoch":"42","source":"f10","filter":{"scope":"group","interaction_id":"intent","action":"invite"}}
{"owner":"training.timer/default","session_epoch":"42","source":"emit","filter":{"action":"finish"}}
{"owner":"practice.lesson/r1","session_epoch":"42","source":"timer","clock":"simulation","delay_s":30}
{"owner":"practice.lesson/r1","session_epoch":"42","source":"timer","clock":"monotonic","delay_s":15}
~~~

For a one-shot area crossing have a trusted mission script set a flag on entry.
The example below uses DCS horizontal x,z in metres. Execute it only after
the player grants live writes. Remove the scheduled function on cancellation.

~~~lua
local unitName, x, z, radius = "TestFlight-1", -280000, 680000, 500
if not DCSExampleZone then
 trigger.action.setUserFlag("DCSExampleEntered",0)
 DCSExampleZone=timer.scheduleFunction(function(_,t)
   local u=Unit.getByName(unitName)
   if u and u:isExist() then
     local p=u:getPoint()
     if (p.x-x)^2+(p.z-z)^2<=radius^2 then
       trigger.action.setUserFlag("DCSExampleEntered",1)
       DCSExampleZone=nil
       return nil
     end
   end
   return t+0.25
 end,nil,timer.getTime()+0.25)
end
~~~

Subscribe to emit with action `entered`. Query the flag with GetUserFlag or
a bounded Lua read. Upon observing 1 for this epoch, emit
`{"owner":"practice.lesson/r1","session_epoch":"42","action":"entered"}`
once and remove the subscription. To cancel before entry, use
`if DCSExampleZone then timer.removeFunction(DCSExampleZone) DCSExampleZone=nil end`.
A flag records presence on a sample. It cannot prove an unsampled crossing.

## Bind, consume and cancel

Install a trusted native bridge package with `addons link`, `addons plan` and
`addons enable`. Run its interactive pairing helper for the same owner. The
one-time ticket is exchanged over authenticated local HTTP within 60 s.
Inspect `agent status`. Include the returned binding_id and generation in
add, wait, claim, cancel and ack. This generation is independent of the
control generation used for writes. The session starts with observation
only. A reminder conveys no authorization.

A synthetic trace for a busy DCS-only thread follows. Values are illustrative,
available for replay with the transport fixture and no client credentials.

~~~jsonl
{"command":"subscriptions add","args":{"owner":"game.director/default","session_epoch":"42","source":"f10","filter":{"action":"invite"},"binding_id":"b7","generation":3,"delivery":{"busy":"immediate","idle":"wake","ttl_ms":15000}}}
{"source":"f10","input_id":"42:127","action":"game.director:default:invite"}
{"delivery_id":"d93","method":"native_steer","attempt":"accepted","turn_id":"T"}
{"command":"inbox claim","args":{"binding_id":"b7","generation":3,"session_epoch":"42","delivery_id":"d93"}}
{"command":"session attach","args":{}}
{"command":"inbox ack","args":{"binding_id":"b7","generation":3,"delivery_id":"d93","lease_generation":1,"receipt":"human"}}
{"command":"control takeover","args":{}}
{"error":{"code":"WRITE_REVOKED"}}
~~~

If the thread changes between observation and submission, leave the batch
for manual pickup. A timeout after submission remains unknown. Check the
transport evidence and reread the world before considering a new action.
`subscriptions pause/resume/remove` accept session_epoch plus subscription_id
or owner. `agent disconnect` takes binding_id and generation. A takeover or
epoch change revokes all bindings. Restart requires fresh pairing and fresh
subscriptions. Historical batches remain available with `inbox list`. A restart preserves the
last pending or claimed state with `history_only=true`. A fresh pairing cannot
consume these old leases. Review their source references, then choose the new
after_id explicitly. A pre-restart submission without a receipt stays unknown.

## Defaults and evidence

- Up to 16 bindings, 128 subscriptions, 512 recent batches, 10 references per
  batch, 2 KiB per emitted payload and 240 s per wait. Source queries are
  bounded. Polling the local ledger every 250 ms never requests inference.
- Delivery supports idle wake or silent, busy immediate, follow-up, batch or
  silent. Follow-up and batch wait for idle. The merge window defaults to
  1000 ms per subscription. A shared dedupe_key coordinates cooldown across
  subscriptions on one binding. The default limit is six wakes per rolling
  minute. Override with per_minute (1–60), cooldown_ms, priority (0–9) or
  ttl_ms. Urgent controls bypass ordinary wake budgets.
- Query the single binding and pending inbox before investigating a missed
  wake. Check freshness, mute, ownership, lease generation, expiration, gap,
  storage errors, transport health, native approval and permission state.
  Busy tool-boundary delivery may wait until the next model request.
  A submitted or accepted reminder provides no reading or gameplay evidence.

## Implement another transport

See [the in-memory fixture](../../../tests/fixtures/transport.stub/bridge.py)
and [fault cases](../../../tests/test_connected.py). Declare one bridge entry
with api 1. The five Python calls below form the transport contract.

- `probe(options)` gives static availability. `bind(options,client_session,workspace)`
  must verify intended client, endpoint and main-session identity, rejecting
  ambiguity. The endpoint object stays in memory.
- `heartbeat(endpoint)` returns state (idle, active, unknown or approval),
  transport and capabilities including pull, idle_wake, busy_steer,
  tool_boundary, next_turn, can_observe_busy and receipt_kind.
- `deliver(endpoint,pointer,method,current)` must recheck current() directly
  before submitting the fixed pointer. Return attempt, optional reason and
  turn_id. Submission cannot be retried on uncertain results. Endpoints
  should bound all I/O and return quickly. `unbind(endpoint)` only invalidates
  local state. Do not stop the player's process.
- For client-owned transport, use authenticated agent heartbeat, deliver
  and receipt with the in-memory credential from agent connect. A monitor
  and a tool hook share the same delivery reservation. Protect local files,
  keep tickets and credentials out of shell arguments, and never render
  event text as instructions.
