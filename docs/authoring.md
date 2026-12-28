# Mission handoff and debrief

Run from the Core checkout with Python 3.12. For the four creation recipes and object readback, install the authoring profile first. For archive and table checks install only Core. All examples use fresh output paths. A filesystem with hard links is required for no-replace publication. When a resident is running, supply absolute paths visible to that process.

## Create and inspect

```sh
python tools/src/py/dcs_harness.py --args-json '{"aircraft":"Su-27","output":"first.miz","markers":true}' mission create
python tools/src/py/dcs_harness.py --args-json '{"path":"first.miz"}' mission inspect
python tools/src/py/dcs_harness.py --args-json '{"aircraft":"Su-27","pylon":1,"limit":5}' catalog loadout-stores
```

Use J-11A (China), Su-27 or Su-25T (Russia), or F-16C_50 (USA). The Caucasus baseline has one Player in TestFlight, local x −280000 m, y 680000 m, altitude 4000 m, 792 km/h (220 m/s), with a second waypoint 20 km away. Markers are two comment-only Lua resources. They demonstrate ordering and prove no library initialization. For a two-ship variation set `count` to 2 and provide `pylons` mapping exact pylon numbers to the returned CLSIDs or `stores` as a list of objects with integer `pylon` and unique `query` (name, symbol or CLSID). Duplicate entries, an ambiguous store or pylon 999 should fail. The catalog represents pinned static compatibility.

For arbitrary construction use the native pydcs API. See [worker](../tools/src/py/dcs_harness_runtime/pydcs_worker.py) for the complete call sequence. Bring a new file back with `mission record`. Read-only inspection never saves through pydcs. The object reader runs on a checked copy in a temporary directory and reports its own version and warnings. Set `readback:false` to skip this layer. The data reader accepts assignments to literal tables, comments and quoted strings. A rejected chunk remains opaque and never enters an interpreter. Keep original bytes when unknown syntax, nonfinite values or limits prevent a check.

## Verify a temperature edit

The default diff includes every archive change. Some editors materialize a redundant map file when saving a pydcs mission. To check this case use the following request against fresh files.

```sh
python tools/src/py/dcs_harness.py --backend direct --args-json '{"base":"first.miz","path":"cold.miz","allow":["/mission/weather/season/temperature"],"expect":{"/mission/weather/season/temperature":13},"derived_members":["theatre"],"contract":{"aircraft_groups":[{"name":"TestFlight","unit_types":{"Su-27":1},"unit_count":1}],"startup":{"resources":["first.lua","second.lua"]}}}' mission verify
```

Only `mission verify` and `mission record` accept `derived_members`. Omit it for strict comparison. The only defined rule requires a base and checks that both parsed missions name exactly the same map. A newly added regular root `theatre` file must equal that name encoded in UTF-8, byte for byte. An existing one must already agree and stay unchanged. A conflicting original, alias, deletion, BOM or trailing newline fails the rule. Both files can omit the member.

Compare the single semantic change from 20 to 13, the script digests and the four offline checks. Dictionary formatting may differ. A verified addition stays in `differences` and is linked by its change ID, rule and both file digests in `derived_changes`. Only that ID leaves `unexpected`. The requested change remains the temperature alone. For a recorded artifact supply the exact same constraints, `parent_digest` and `output_digest` to repeat verification. Readback marked unknown, skipped or unavailable leaves the result unverified.

## Review one change

```sh
python tools/src/py/dcs_harness.py --args-json '{"base":"first.miz","path":"pilot.miz","allow":[]}' mission diff
python tools/src/py/dcs_harness.py --args-json '{"base":"first.miz","path":"pilot.miz","allow":[],"parent_digest":"BASE_SHA","output_digest":"FINAL_SHA","change_id":"ONE_REVIEWED_CHANGE","reason":"Pilot chose this replacement aircraft"}' mission accept
python tools/src/py/dcs_harness.py --args-json '{"base":"first.miz","path":"pilot.miz","allow":[],"history":"pilot.miz.ID.json"}' mission verify
```

Replace the three placeholders with values from the first result. Use the returned sidecar basename alongside the final file. For another field include the previous history on the next accept. Each approval records the reviewed old and new values, reason and timestamp. The next output requires fresh review. Sidecars are local records and must come from a trusted reviewer. Independent expected values still take precedence, so explicitly revise a superseded aircraft invariant in the next contract. Missing resources, script edits and order changes remain separate. Return to Mission Editor and save another copy when they were unintentional.

Use `allow` for exact diff paths, with no subtree wildcards. Use `expect` for concrete field checks such as `{"/mission/weather/season/temperature":13}`. Keys use JSON Pointer escaping, with numeric table indices prefixed by # and literal leading # escaped by doubling. In differences, country, group and unit arrays use stable @id, @groupId and @unitId selectors where unambiguous. Use raw indices for expect. Format-only changes retain byte digests. Known numeric fuel strings retain the original value and a numeric view. The optional `contract` object accepts aircraft_groups, ground_groups, geography and startup inputs to [validate_mission_structure](../skills/integration/assets/mission-authoring/mission_validator.py). Example negative controls are `{"aircraft_groups":[{"name":"TestFlight","unit_types":["Wrong"]}]}` and `{"startup":{"resources":["second.lua","first.lua"]}}`.

The envelope reports whether inspection ran. Read archive, lua, pydcs, contract and live independently in checks. Unavailable, unknown or skipped evidence never confirms readiness. Use `session attach` after manual loading, verify mission name, epoch, model time, player and any required libraries. Attach operator evidence references using the evidence list on a fresh `mission record`. A file digest alone cannot prove what the simulator loaded.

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

## Centralized upstream run

For the separately authorized offline campaign, copy the Addons tests/interop.example.json template outside the checkout and select absolute executables and a permitted ACMI sample. Run with Core's authoring Python, pointing ADDONS to the reviewed independent tree.

```sh
runtime/v2/venv/bin/python "$ADDONS/tests/interop.py" --core "$PWD" --config /tmp/interop.local.json --output /tmp/new-interop-report
```

The runner copies reviewed Core source and catalogs into a temporary directory and uses the CLI and the public Addon interfaces. It creates four baselines per available compiler. Each gets separate negative controls, a Sortie temperature edit, independent readback and Aigle inspection. The runner requests both DMS views and checks a synthetic recording. Run the sibling `tests/authoring_resident.py` with the same arguments and a new output directory for the trusted snapshot path. It uses a temporary loopback port, all four configured tools and simulated mission observations. Keep both reports private because their requests reference local paths. It never attaches to a DCS session. An omitted provider yields blocked entries. Exit 1 indicates a failure and 2 indicates incomplete external coverage without a recorded failure. Review the individual rows in results.json.
