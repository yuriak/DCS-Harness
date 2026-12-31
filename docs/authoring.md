# Mission handoff and debrief

Run from the Core checkout with Python 3.12. For air starts and object readback, install the [author profile](workflows.md#setup) first. For archive and table checks install only Core. All examples use fresh output paths. A filesystem with hard links is required for no-replace publication. When a resident is running, supply absolute paths visible to that process.

## Plan and revise

See [the runnable SDK walkthrough](workflows.md) for a full example. `mission overview` reads groups, slots, routes, activation, simple time estimates, tasks, zones, triggers and script references directly from the archive. It accepts query, offset and limit. A failed object-model import need not prevent a literal table read.

For `mission create`, choose an airframe ID supported by the pinned plane or helicopter map and its pydcs country. The original presets supply a default country. Other types require an explicit country. Supply the terrain class name and an explicit start away from Caucasus. Each start or waypoint has x, y, alt in metres and speed in m/s. Use a positive in-flight altitude, one to 64 waypoints and a supported group size from one to four. `Player` selects one aircraft, `Client` configures all units as player slots. The isolated worker omits automatic local livery selection. Confirm aircraft flyability, module access, loadout, terrain clearance and actual navigation in the simulator.

```json
{"output":"rotor.miz","terrain":"Syria","country":"USA","aircraft":"UH-1H","group":"Transport","start":{"x":5000,"y":9000,"alt":2000,"speed":50},"waypoints":[{"x":6500,"y":11000,"alt":1500,"speed":50}]}
```

## Create and inspect

```sh
python tools/src/py/dcs_harness.py --args-json '{"aircraft":"Su-27","output":"first.miz","markers":true}' mission create
python tools/src/py/dcs_harness.py --args-json '{"path":"first.miz"}' mission inspect
python tools/src/py/dcs_harness.py --args-json '{"aircraft":"Su-27","pylon":1,"limit":5}' catalog loadout-stores
```

The default presets are J-11A (China), Su-27 or Su-25T (Russia), or F-16C_50 (USA). The Caucasus baseline has one Player in TestFlight, local x −280000 m, y 680000 m, altitude 4000 m, 792 km/h (220 m/s), with a second waypoint 20 km away. Markers are two comment-only Lua resources. They demonstrate ordering and prove no library initialization. For a two-ship variation set `count` to 2 and provide `pylons` mapping exact pylon numbers to the returned CLSIDs or `stores` as a list of objects with integer `pylon` and unique `query` (name, symbol or CLSID). Duplicate entries, an ambiguous store or pylon 999 should fail. The catalog represents pinned static compatibility.

For an existing file, try [mission edit](workflows.md#first-useful-change) to change existing literal fields without a full model rewrite. For construction beyond `mission create`, use the native pydcs API. See [worker](../tools/src/py/dcs_harness_runtime/pydcs_worker.py) for the complete call sequence. Bring a new file back with `mission record`. Read-only inspection never saves through pydcs. The object reader runs on a checked copy in a temporary directory and reports its own version and warnings. Set `readback:false` to skip this layer. The data reader accepts assignments to literal tables, comments and quoted strings. A rejected chunk remains opaque and never enters an interpreter. Keep original bytes when unknown syntax, nonfinite values or limits prevent a check.

## Verify a handoff

For the two files from the [SDK walkthrough](workflows.md#first-useful-change),
put their absolute paths in a UTF-8 `request.json` in the Core folder. In the
request below, replace the filenames with those paths. Use forward slashes or
escape backslashes on Windows. The start time is in seconds after midnight.

```json
{
  "base": "original.miz",
  "path": "morning.miz",
  "allow": ["/mission/start_time"],
  "expect": {"/mission/start_time": 21600},
  "contract": {
    "aircraft_groups": [
      {"name": "Trainer", "unit_types": {"A-10C": 2}, "unit_count": 2}
    ]
  }
}
```

Run `sh start.sh --backend direct --args-json @request.json mission verify`
or `.\start.bat --backend direct --args-json "@request.json" mission verify`.
Check both Client slots with `mission overview`. Confirm the aircraft,
startup resources and any script dependencies before handing off the copy.

Only `mission verify` and `mission record` accept `derived_members`. Omit it for strict comparison. The only defined rule requires a base and checks that both parsed missions name exactly the same map. A newly added regular root `theatre` file must equal that name encoded in UTF-8, byte for byte. An existing one must already agree and stay unchanged. A conflicting original, alias, deletion, BOM or trailing newline fails the rule. Both files can omit the member.

Compare the requested change, script digests and four offline checks. Dictionary formatting may differ. A verified addition stays in `differences` and is linked by its change ID, rule and both file digests in `derived_changes`. Only that ID leaves `unexpected`. For a recorded artifact supply the exact same constraints, `parent_digest` and `output_digest` to repeat verification. Readback marked unknown, skipped or unavailable leaves the result unverified.

## Review one change

The following is a separate review flow for `first.miz` from [Create and inspect](#create-and-inspect) and an editor copy named `pilot.miz`. Run `mission diff` first. Accept a change only when the player has approved the specific difference.

```sh
python tools/src/py/dcs_harness.py --args-json '{"base":"first.miz","path":"pilot.miz","allow":[]}' mission diff
python tools/src/py/dcs_harness.py --args-json '{"base":"first.miz","path":"pilot.miz","allow":[],"parent_digest":"BASE_SHA","output_digest":"FINAL_SHA","change_id":"ONE_REVIEWED_CHANGE","reason":"Pilot chose this replacement aircraft"}' mission accept
python tools/src/py/dcs_harness.py --args-json '{"base":"first.miz","path":"pilot.miz","allow":[],"history":"pilot.miz.ID.json"}' mission verify
```

Replace the three placeholders with values from the first result. Use the returned sidecar basename alongside the final file. For another field include the previous history on the next accept. Each approval records the reviewed old and new values, reason and timestamp. The next output requires fresh review. Sidecars are local records and must come from a trusted reviewer. Independent expected values still take precedence, so explicitly revise a superseded aircraft invariant in the next contract. Missing resources, script edits and order changes remain separate. Return to Mission Editor and save another copy when they were unintentional.

Use `allow` for exact diff paths, with no subtree wildcards. Use `expect` for concrete field checks such as `{"/mission/start_time":21600}`. Keys use JSON Pointer escaping, with numeric table indices prefixed by # and literal leading # escaped by doubling. In differences, country, group and unit arrays use stable @id, @groupId and @unitId selectors where unambiguous. Use raw indices for expect. Format-only changes retain byte digests. Known numeric fuel strings retain the original value and a numeric view. The optional `contract` object accepts aircraft_groups, ground_groups, geography and startup inputs to [validate_mission_structure](../skills/integration/assets/mission-authoring/mission_validator.py). Example negative controls are `{"aircraft_groups":[{"name":"TestFlight","unit_types":["Wrong"]}]}` and `{"startup":{"resources":["second.lua","first.lua"]}}`.

The envelope reports whether inspection ran. Read archive, lua, pydcs, contract and live independently in checks. Unavailable, unknown or skipped evidence never confirms readiness. Use `session attach` after manual loading, verify mission name, epoch, model time, player and any required libraries. Attach operator evidence references using the evidence list on a fresh `mission record`. A file digest alone cannot prove what the simulator loaded. The hook may report `tempMission.miz` after an editor launch. Record the actual basename, occupied unit and group, session epoch, theatre and relevant prerequisites. Keep an exact-filename requirement in force if it was part of the approved plan. A matching slot alone cannot substitute for it.

## Evidence after a flight

```sh
python tools/src/py/dcs_harness.py --backend server --args-json '{"limit":500}' events query > flight-events.json
python tools/src/py/dcs_harness.py --backend server control history > flight-operations.json
python tools/src/py/dcs_harness.py --backend direct --args-json '{"events":"flight-events.json","operations":"flight-operations.json","output":"review","stop_reason":"Pilot stopped","gaps":["Bounded event export"]}' debrief summarize
```

Supply event/operation arrays or exported envelopes. Omit events only on a resident for a bounded collector query. Use a fresh output directory for summary.json and summary.md. Select session_id if a file spans sessions. Supply participants, stop_reason, timebase (pause and rate history), and gaps where known. Unknown effects remain unresolved. The optional acmi field takes an evidence.dms result or its exported envelope. Preserve original evidence files separately.

Clock mapping is explicit. For example, with matching session identities, supply
```json
{"alignment":{"basis":"Pilot identified the takeoff in both files","offset_s":2,"error_s":1,"objects":{"Flight 1":"ACMI-7"},"comparisons":[{"event_id":13,"event_type":"takeoff","acmi_s":44,"unit":"Flight 1","acmi_unit":"ACMI-7"}]}}
```
Comparisons are reviewer-supplied observations. Different identities, clocks outside tolerance and conflicting events stay separate. Review redacted case candidates before sharing. Keep raw mission, operations, sidecars and traces private.

## Optional interoperability checks

Copy Addons’ `tests/interop.example.json` outside the checkout and select absolute executables and a permitted ACMI sample. Run from Core using its authoring Python. Set ADDONS to your reviewed collection path, for example `ADDONS="$PWD/addons"`.

```sh
runtime/v2/venv/bin/python "$ADDONS/tests/interop.py" --core "$PWD" --config /tmp/interop.local.json --output /tmp/new-interop-report
```

The runner copies reviewed Core source and catalogs into a temporary directory and uses the CLI and the public Addon interfaces. It creates four baselines per available compiler. Each gets separate negative controls, a Sortie temperature edit, independent readback and Aigle inspection. The runner requests both DMS views and checks a synthetic recording. Run the sibling `tests/authoring_resident.py` with the same arguments and a new output directory for the trusted snapshot path. It uses a temporary loopback port, all four configured tools and simulated mission observations. Keep both reports private because their requests reference local paths. It never attaches to a DCS session. An omitted provider yields blocked entries. Exit 1 indicates a failure and 2 indicates incomplete external coverage without a recorded failure. Review the individual rows in results.json.
