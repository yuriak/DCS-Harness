# Candidate verification

These are instructions for a separately authorized run. No results are implied. Work from a clean copy with the [selected pins](migration.md), local Python 3.12 and an independent, reviewed Addons tree. No live config or active resident is needed. Prepare Lua 5.1 for the separate timer fixture.

```sh
sh setup.sh --profile development
PY=runtime/v2/venv/bin/python
ADDONS=../DCS-Harness-Addons
"$PY" tools/verify.py --suite all-offline --addons "$ADDONS" --list
"$PY" tools/verify.py --suite offline
"$PY" tools/verify.py --suite adapters --addons "$ADDONS"
"$PY" tools/verify.py --suite all-offline --addons "$ADDONS" --config /tmp/interop.local.json --output /tmp/dcs-first-review
```

Use a new evidence path per attempt. Keep the first manifest and logs, including the repeated telemetry group. The default evidence location is runtime/v2/verification. The adapters group loads trusted test code and fake endpoints. It checks the package catalog against actual exports and runs a POSIX private socket fixture with websockets 15.0.1. A missing suite or zero discovered tests is a failure. Review the supplied tree before selecting it. The real offline interop group needs separate upstream installations, an authorized ACMI copy and a local file based on tests/interop.example.json in the Addons tree. Without them A19 is blocked. Exit 0 indicates successful selected automated groups, 1 failure, 2 blocked. A group result cannot stand in for an independent case or a real client.

## Panel checks

Core serves the source files in [web](../tools/src/py/dcs_harness_runtime/web) directly as static version 2. To build separately, copy index.html, panel.css and panel.js together without substitution. Only the resident injects a fresh panel token. The client checks API 2 and discards the cursor after connection failure. No JavaScript dependencies are needed for players.

For a local acceptance run with Playwright and Chromium already available, use `"$PY" tests/browser_panel.py`. The first pass uses sanitized routed responses. The second opens two tabs on an isolated resident with simulated RPC. Set PANEL_EVIDENCE to an existing private directory to capture both viewport sizes. Also compare the real panel with CLI on a separate supervised flight. Check no-connection, two bindings, suppressed delivery, unverified write, owner conflict and changed file fields at 390×844 and 1440×900. Confirm revoked pages cannot act, takeover remains visible, and service loss prevents resume. With no browser, exercise the loopback API tests and use session status, agent status, addons list, control history and mission diff from CLI. Browser behavior remains unverified in that case.

Keep native clients, simulator flights, Windows profiles and private missions outside the automated groups. Record versions, clocks, first observations, manual interventions, remaining objects and evidence gaps. Never share raw credentials, conversations or player files.

Record the actual environment with `"$PY" -m pip freeze` in private evidence. Review local paths before sharing. See the [direct dependency decisions](dependencies.md).
