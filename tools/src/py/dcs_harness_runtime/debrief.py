"""Evidence-only summaries. Never assign scores or infer an actor from timing."""

import json
import math
import re
from pathlib import Path

from .artifacts import canonical, read
from .result import ErrorCode, HarnessError


def _source(value, key):
    if isinstance(value, str):
        value = json.loads(read(Path(value)))
    if isinstance(value, dict):
        value = value.get("data", value)
        if isinstance(value, dict) and key:
            value = value[key]
    return value


def _time(value):
    return type(value) in (int, float) and math.isfinite(value)


def _compact(row, names):
    return {k: row[k] for k in names if k in row}


def _compare(report, acmi, alignment):
    # Compare only explicit object correspondences and the same measured field.
    if not acmi:
        return
    if not isinstance(acmi, dict) or acmi.get("status") != "pass":
        report["gaps"].append("ACMI unavailable or parsing failed")
        return
    report["sources"].append("acmi")
    report["acmi"] = _compact(
        acmi,
        [
            "sha256",
            "algorithm",
            "version",
            "expected_pin",
            "identity_source",
            "sample_dt",
            "track_sample",
            "timebase",
            "facts",
            "summary",
            "session_id",
        ],
    )
    session = report["session_id"]
    if not session or acmi.get("session_id") != session:
        report["conflicts"].append(
            "Session identity is missing or differs. Sources remain separate."
        )
        return
    if not (
        alignment.get("basis")
        and _time(alignment.get("offset_s"))
        and _time(alignment.get("error_s"))
        and alignment["error_s"] >= 0
    ):
        report["gaps"].append("Missing clock mapping. Times remain in native units.")
        return
    report["alignment"] = alignment
    objects = alignment.get("objects", {})
    for pair in alignment.get("comparisons", []):
        event = next(
            (row for row in report["timeline"] if row.get("id") == pair["event_id"]),
            None,
        )
        if (
            not event
            or not _time(event.get("mission_time"))
            or not _time(pair.get("acmi_s"))
            or pair["unit"]
            not in {
                event.get(role, {}).get("unit_name") for role in ("initiator", "target")
            }
            or not objects.get(pair["unit"])
            or objects[pair["unit"]] != pair["acmi_unit"]
        ):
            report["gaps"].append("Object or time mapping unavailable")
            continue
        delta = event["mission_time"] - (pair["acmi_s"] + alignment["offset_s"])
        if (
            abs(delta) > alignment["error_s"]
            or event["event_type"] != pair["event_type"]
        ):
            report["conflicts"].append(
                dict(
                    harness=event,
                    acmi=pair,
                    delta_s=delta,
                    basis="user-supplied comparison",
                )
            )


def _markdown(data):
    # Escape player strings as literal JSON, including embedded newlines and HTML.
    lines = [
        "# Flight evidence",
        "",
        f"Recorded {len(data['timeline'])} events and {len(data['operations'])} operations. "
        f"{len(data['unresolved'])} operations still need effect evidence.",
        "",
        f"Review {len(data['gaps'])} coverage gaps and {len(data['conflicts'])} source conflicts. "
        "Times below use mission seconds unless indicated.",
        "",
    ]
    for name in (
        "session_id",
        "participants",
        "counts",
        "interpretation",
        "handoff",
        "start",
        "end",
        "stop_reason",
        "sources",
        "timebase",
        "timeline",
        "operations",
        "f10",
        "acmi",
        "alignment",
        "gaps",
        "conflicts",
        "unresolved",
        "case_candidates",
    ):
        if name not in data:
            continue
        lines.extend(["## " + name.replace("_", " ").title(), ""])
        if name == "timeline":
            for event in data[name]:
                t = event.get("mission_time")
                kind = event.get("event_type", "unknown")
                source = event.get("source", "unknown")
                unit = event.get("initiator", {}).get("unit_name")
                target = event.get("target", {}).get("unit_name")
                text = f"{t if t is not None else '?'}s | {kind} | {unit or '?'} → {target or '?'} | {source} #{event.get('id', '?')}"
                lines.append("    " + json.dumps(text, ensure_ascii=False)[1:-1])
            lines.append("")
            continue
        values = data[name] if isinstance(data[name], list) else [data[name]]
        lines.extend("    " + json.dumps(v, ensure_ascii=False) for v in values)
        lines.append("")
    return "\n".join(lines)


def summarize(runtime, args):
    gaps = list(args.get("gaps", []))
    if "events" not in args:
        if runtime.mode != "resident":
            raise HarnessError(
                ErrorCode.CAPABILITY_UNAVAILABLE,
                "Supply events or connect to the resident event collector",
            )
        result = runtime.dispatch("events", "query", {"limit": 500})
        if not result.ok:
            raise HarnessError(
                ErrorCode.CAPABILITY_UNAVAILABLE,
                "Event collector unavailable",
                details=result.error.to_dict(),
            )
        events = result.data["events"]
        if len(events) == 500:
            gaps.append("Current query limited to 500 events")
    else:
        events = _source(args["events"], "events")
    operations = _source(args.get("operations", []), "operations")
    if "operations" not in args and "events" not in args and runtime.mode == "resident":
        history = runtime.dispatch("control", "history", {})
        if history.ok:
            operations = history.data["operations"]
            if len(operations) == 200:
                gaps.append("Current history limited to 200 operations")

    if (
        not isinstance(events, list)
        or not isinstance(operations, list)
        or len(events) + len(operations) > 10000
    ):
        raise ValueError(
            "Supply bounded arrays of up to 10,000 observations and actions combined"
        )
    sessions = {e["session_id"] for e in events if e.get("session_id") is not None}
    session = args.get("session_id")
    if not session and len(sessions) > 1:
        raise ValueError("Select a single session_id")
    session = session or next(iter(sessions), None)
    if session is None:
        gaps.append("No verified session identity")
    timeline = [
        _compact(
            e,
            (
                "id",
                "event_type",
                "source",
                "sources",
                "mission_time",
                "received_at",
                "session_id",
                "attribution",
            ),
        )
        for e in events
        if e.get("session_id") == session
    ]
    participants = set()
    for event, row in zip(
        (e for e in events if e.get("session_id") == session), timeline
    ):
        normalized = event.get("normalized") or {}
        for role in ("initiator", "target"):
            entity = normalized.get(role) or {}
            if isinstance(entity, dict):
                row[role] = _compact(
                    entity,
                    (
                        "unit_name",
                        "unit_id",
                        "group_name",
                        "group_id",
                        "coalition",
                        "kind",
                        "object_id",
                        "object_name",
                        "type",
                    ),
                )
                if entity.get("unit_name"):
                    participants.add(str(entity["unit_name"]))
    if len(timeline) < len(events):
        gaps.append("Excluded foreign or unidentified events")
    timeline.sort(
        key=lambda e: e["mission_time"] if _time(e.get("mission_time")) else math.inf
    )
    times = [e["mission_time"] for e in timeline if _time(e.get("mission_time"))]
    if len(times) != len(timeline) or not times:
        gaps.append("Mission-time coverage incomplete")
    actions = [
        _compact(
            o,
            (
                "operation_id",
                "operation",
                "owner",
                "session_epoch",
                "command",
                "accepted",
                "effect",
                "observation",
                "checked_at",
                "evidence_refs",
            ),
        )
        for o in operations
        if o.get("session_epoch") == session and session is not None
    ]
    if len(actions) != len(operations):
        gaps.append("Operations outside the matched epoch omitted")
    if "operations" not in args and not operations:
        gaps.append("No operation export supplied")
    report = dict(
        schema=1,
        session_id=session,
        start=min(times, default=None),
        end=max(times, default=None),
        sources=["harness"],
        timebase=args.get(
            "timebase", {"clock": "mission seconds", "pause_and_rate": "unknown"}
        ),
        timeline=timeline,
        participants=args.get("participants", sorted(participants)),
        operations=actions,
        f10=[
            e
            for e in timeline
            if e.get("event_type")
            in ("group_command", "mission_command", "coalition_command", "f10")
        ],
        gaps=gaps,
        conflicts=[],
        unresolved=[
            a.get("operation_id")
            for a in actions
            if a.get("effect") not in ("verified", "observed")
        ],
        stop_reason=args.get("stop_reason", "unknown"),
        case_candidates=[
            {
                "observed": e["event_type"],
                "evidence": "event",
                "time_s": e.get("mission_time"),
            }
            for e in timeline
            if re.fullmatch("[a-z_]{1,48}", str(e.get("event_type", "")))
        ][:12],
    )
    try:
        acmi = _source(args.get("acmi"), None)
        _compare(report, acmi, args.get("alignment", {}))
        if not acmi:
            gaps.append("No ACMI evidence supplied")
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        gaps.append("Unusable ACMI input or mapping. Review separately.")
    from collections import Counter

    report["counts"] = dict(
        Counter(str(e.get("event_type", "unknown")) for e in timeline)
    )
    report["interpretation"] = {
        "source": "user_or_agent",
        "notes": args.get("notes", []),
        "decisions": args.get("decisions", []),
    }
    report["handoff"] = {
        "mission_digest": args.get("mission_digest"),
        "next_questions": args.get("next_questions", []),
        "recheck": "Attach and re-establish object identity before reuse.",
    }
    markdown = _markdown(report)
    if args.get("output"):
        folder = Path(args["output"])
        folder.mkdir(parents=True, exist_ok=False)
        with (folder / "summary.json").open("xb") as target:
            target.write(canonical(report))
        with (folder / "summary.md").open("x", encoding="utf-8") as target:
            target.write(markdown)
    return {
        "outcome": {
            "status": "partial"
            if gaps or report["conflicts"] or report["unresolved"]
            else "summarized",
            "unresolved": len(report["unresolved"]),
        },
        "summary": report,
        "markdown": markdown,
    }
