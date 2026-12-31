"""Data-only mission planning and conservative, scalar-only revision."""

import io
import json
import math
import zipfile
from collections import Counter
from pathlib import Path

from .artifacts import publish, read, slots
from .miz_data import (
    GRAMMAR,
    by_identity,
    differences,
    digest,
    open_archive,
    pointer,
    portable,
    summary,
    walk,
)


def rows(value):
    return value if isinstance(value, dict) else {}


def ordered(value):
    return [
        row
        for _, row in sorted(
            rows(value).items(), key=lambda pair: (isinstance(pair[0], str), pair[0])
        )
        if isinstance(row, dict)
    ]


def numeric(v):
    return type(v) in (int, float) and math.isfinite(v)


def route(group):
    result = []
    last = None
    length = duration = 0
    for p in ordered(rows(group.get("route")).get("points")):
        leg = seconds = None
        if last is not None:
            speed = p.get("speed")
            if all(numeric(r.get(k)) for r in (last, p) for k in ("x", "y")):
                leg = math.hypot(p["x"] - last["x"], p["y"] - last["y"])
                if numeric(speed) and speed > 0:
                    seconds = leg / speed
            length = length + leg if length is not None and leg is not None else None
            duration = (
                duration + seconds
                if duration is not None and seconds is not None
                else None
            )
        last = p
        if len(result) < 64:
            result.append(
                dict(
                    **{
                        k: p.get(k)
                        for k in (
                            "name",
                            "x",
                            "y",
                            "alt",
                            "alt_type",
                            "speed",
                            "type",
                            "action",
                            "ETA",
                            "ETA_locked",
                        )
                    },
                    leg_m=leg,
                    estimated_s=seconds,
                    elapsed_s=duration,
                )
            )
    if len(result) < 2:
        length = duration = None
    return {
        "points": result,
        "distance_m": length,
        "travel_s": duration,
        "points_truncated": len(rows(rows(group.get("route")).get("points"))) > 64,
    }


def overview(runtime, args):
    raw = read(Path(args["path"]))
    archive = open_archive(raw)
    m = archive["tables"].get("mission")
    if not m:
        return {
            "outcome": {"status": "unknown"},
            "opaque": archive["opaque"],
            "digest": digest(raw),
            "next": "Inspect opaque members in the Mission Editor.",
        }
    groups = []
    concerns = []
    totals = Counter()
    query = str(args.get("query", "")).casefold()
    player_slots = slots(archive)
    if not player_slots:
        concerns.append(
            "No Player or Client aircraft found. Check intended roles or dynamic slots."
        )
    if archive["missing"]:
        concerns.append("Resolve missing resources before packaging.")
    for side, coal in rows(m.get("coalition")).items():
        for nation in ordered(rows(coal).get("country")):
            for kind, category in nation.items():
                for group in ordered(rows(category).get("group")):
                    units = ordered(group.get("units"))
                    totals[str(kind)] += len(units)
                    label = str(group.get("name", ""))
                    if query and not any(
                        query in str(token).casefold()
                        for token in (
                            side,
                            kind,
                            label,
                            nation.get("name"),
                            *(
                                u.get(k)
                                for u in units
                                for k in ("type", "name", "skill")
                            ),
                        )
                    ):
                        continue
                    path = route(group)
                    delay = group.get("start_time")
                    conditional = bool(
                        group.get("lateActivation") or group.get("uncontrolled")
                    )
                    eta = (
                        delay + path["travel_s"]
                        if not conditional
                        and numeric(delay)
                        and path["travel_s"] is not None
                        else None
                    )
                    tasks = Counter(
                        str(v["id"])
                        for _, v in walk(group, ())
                        if isinstance(v, dict)
                        and "params" in v
                        and isinstance(v.get("id"), str)
                    )
                    if any(u.get("skill") in ("Player", "Client") for u in units):
                        if conditional:
                            concerns.append(
                                "Check activation for player group " + label
                            )
                        if path["travel_s"] is None:
                            concerns.append("Unknown route time for " + label)
                    groups.append(
                        {
                            "side": side,
                            "country": nation.get("name"),
                            "category": kind,
                            "name": label,
                            "id": group.get("groupId"),
                            "task": group.get("task"),
                            "tasks": tasks,
                            "start_s": delay,
                            "conditional_start": conditional,
                            "estimated_arrival_s": eta,
                            "units": [
                                {
                                    k: u.get(k)
                                    for k in ("name", "unitId", "type", "skill")
                                }
                                for u in units[:32]
                            ],
                            "count": len(units),
                            "route": path,
                        }
                    )
    offset = max(0, int(args.get("offset", 0)))
    end = offset + min(32, max(1, int(args.get("limit", 8))))
    triggers = [
        {
            "name": r.get("comment"),
            "kind": r.get("predicate"),
            "conditions": [c.get("predicate") for c in ordered(r.get("rules"))[:12]],
            "actions": [a.get("predicate") for a in ordered(r.get("actions"))[:12]],
        }
        for r in ordered(m.get("trigrules"))[:64]
    ]
    zones = ordered(rows(m.get("triggers")).get("zones"))
    dictionaries = [
        t for name, t in archive["tables"].items() if name.endswith("/dictionary")
    ]
    briefing = {
        k: summary(
            next(
                (d[m[k]] for d in dictionaries if isinstance(m[k], str) and m[k] in d),
                m[k],
            )
        )
        for k in ("descriptionText", "descriptionBlueTask", "descriptionRedTask")
        if k in m
    }
    result = {
        "outcome": {
            "status": "fail"
            if archive["missing"]
            else "unknown"
            if archive["opaque"]
            else "inspected"
        },
        "digest": digest(raw),
        "theatre": m.get("theatre"),
        "date": portable(m.get("date")),
        "time_of_day_s": m.get("start_time"),
        "mods": portable(m.get("requiredModules")),
        "weather": summary(m.get("weather")),
        "briefing": briefing,
        "slots": player_slots[:64],
        "slot_count": len(player_slots),
        "units": totals,
        "groups": groups[offset:end],
        "matched": len(groups),
        "next_offset": end if end < len(groups) else None,
        "triggers": triggers,
        "trigger_count": len(rows(m.get("trigrules"))),
        "zones": [
            {k: z.get(k) for k in ("name", "x", "y", "radius", "type")}
            for z in zones[:64]
        ],
        "zone_count": len(zones),
        "scripts": [n for n in archive["members"] if n.lower().endswith(".lua")][:64],
        "missing": archive["missing"],
        "opaque": archive["opaque"],
        "review": concerns[:10],
        "assumptions": "Mission x/y metres. Straight segments at destination point speed in m/s. Excludes taxi, climbs, wind, holds, scripts and AI. Conditional starts have no absolute ETA. Static read only.",
    }
    runtime.artifact_summary = {
        k: result[k]
        for k in ("digest", "theatre", "slot_count", "matched", "review", "outcome")
    }
    return result


def spans(text, data):
    from lark import Lark

    parser = Lark(GRAMMAR, parser="lalr", propagate_positions=True)

    # The validated data transform preserves source order and rejects duplicate keys.
    def visit(node, table, path):
        if node.data != "table" or len(node.children) != len(table):
            raise ValueError("Unsupported table")
        field = {"country": "id", "group": "groupId", "units": "unitId"}.get(path[-1])
        index = by_identity(table, field) if field else None
        for (key, v), pair in zip(table.items(), node.children):
            item = pair.children[-1]
            part = "@" + field + "=" + str(v[field]) if index is not None else key
            here = (*path, part)
            if isinstance(v, dict):
                yield from visit(item, v, here)
            else:
                yield pointer(here), (item.meta.start_pos, item.meta.end_pos, v)

    yield from visit(parser.parse(text).children[1], data, ("mission",))


def edit(args):
    path, output = Path(args["path"]), Path(args["output"])
    if output.suffix.lower() != ".miz" or output.exists():
        raise ValueError("Choose a new .miz path")
    raw = read(path)
    if digest(raw) != args["parent_digest"]:
        raise ValueError("Stale source digest")
    old = open_archive(raw)
    table = old["tables"].get("mission")
    changes = args["changes"]
    if not table or not isinstance(changes, dict) or not 1 <= len(changes) <= 64:
        raise ValueError("Use an existing, readable mission and 1–64 scalar changes.")
    buf = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(raw)) as src, zipfile.ZipFile(buf, "w") as dest:
        dest.comment = src.comment
        b = src.read("mission")
        text = b.decode("utf-8-sig")
        substitutions = []
        for key, (start, end, prior) in spans(text, table):
            if key not in changes:
                continue
            v = changes[key]
            if not (
                (numeric(v) and numeric(prior))
                or (type(prior) == type(v) and isinstance(v, (bool, str)))
            ):
                raise ValueError("Keep scalar types unchanged")
            if isinstance(v, str) and (
                len(v) > 4096 or any(ord(c) < 32 and c not in "\n\t\r" for c in v)
            ):
                raise ValueError("Unsupported text")
            substitutions.append(
                (start, end, json.dumps(v, allow_nan=False, ensure_ascii=False))
            )
        if len(substitutions) != len(changes):
            raise ValueError("Use exact existing paths from mission diff")
        for start, end, token in reversed(substitutions):
            text = text[:start] + token + text[end:]
        marked = text.encode("utf-8-sig" if b.startswith(b"\xef\xbb\xbf") else "utf8")
        for item in src.infolist():
            data = marked if item.filename == "mission" else src.read(item)
            dest.writestr(item, data)
    new = buf.getvalue()
    after = open_archive(new)
    delta = differences(old, after)
    if (
        {row["path"]: row["new"] for row in delta}
        != {k: summary(v) for k, v in changes.items()}
        or any(row["identity"] == "ambiguous" for row in delta)
        or after["missing"] != old["missing"]
    ):
        raise ValueError(
            "Unmatched edit, ambiguous identity, new missing resources or no-op"
        )
    publish(output, new)
    return {
        "outcome": {
            "status": "unknown" if after["opaque"] or after["missing"] else "pass",
            "live_verified": False,
        },
        "parent_digest": digest(raw),
        "output_digest": digest(new),
        "differences": delta,
        "opaque": after["opaque"],
        "missing": after["missing"],
        "next": "mission verify with base and expect",
    }
