# DCS-Harness changelog

## 2.1.0rc1 · 2027-01-01

- Joint distribution with a pinned Addons source, native Windows and WSL launcher and installed Python client.
- Search, static guides, provider review and snapshot rollback. Same-session refresh, interruptible change waits and explicit object guards.
- Read external missions, estimate routes, edit literal fields, configure terrain and multiplayer slots, and distinguish invocation from task results.
- [Skills and workflows](docs/skills.md) cover offline editing, live observation and the 12-package collection. See [verification scope](docs/verification.md) and [upgrade notes](docs/migration.md).

## 2.0.0rc1 · 2026-12-28

Python 3.12+, API 2 and Addon schema 1.

- Preserve valid bindings and resources during a soft pause. Recheck attachment, authorization and event boundaries before resuming. Revoke on takeover and use explicitly authorized cleanup.
- Check mission archive changes against the requested edit. Fence historical F10 inputs and record a bounded completion handoff for supported bridges.
- Fix the initial state of imported packages, restore legacy resident plugin operations and test loopback panel actions with two clients.
- Select offline, author, live, full or development dependencies. Use c6e16c8 for pydcs and refreshed aircraft and Caucasus data.
- Separate the v2 workspace from previous environments. Route stateful work through one local resident with revocable control, bounded waits and a journal.
- Inspect missions as data, compare copies, scope approvals and export evidence-based debriefs.
- Add digest-reviewed packages, a passive inbox, native transport interface and optional bilingual panel. Director knowledge and client implementations now ship separately.

Read [migration and rollback](docs/migration.md) before using existing workspaces.
