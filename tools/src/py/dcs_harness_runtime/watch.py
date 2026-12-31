"""Bounded change feed. Caller-owned cursors are observations, never authority."""

import hashlib
import json
import math
import threading
import time
from copy import deepcopy
from datetime import datetime

from .control import reject

FIELDS = {
    "altitude_m",
    "ground_speed_mps",
    "vertical_speed_mps",
    "fuel_fraction",
    "life",
    "in_air",
    "distance_m",
}


def number(v):
    if type(v) not in (float, int) or not math.isfinite(v):
        raise ValueError("Expected finite number")
    return v


def measure(rule, unit):
    field = rule["field"]
    if field == "altitude_m":
        return unit["position"]["y_m"]
    if field == "distance_m":
        pos = unit["position"]
        return math.hypot(
            pos["x_m"] - number(rule["x_m"]), pos["z_m"] - number(rule["z_m"])
        )
    return unit[field]


def level(rule, value, prior):
    if value is None:
        return None
    if rule["field"] == "in_air":
        return bool(value)
    margin = number(rule.get("hysteresis", 0))
    threshold = number(rule["threshold"])
    if margin < 0:
        raise ValueError("Negative margin")
    if prior is None:
        return value >= threshold
    return value >= threshold + (-margin if prior else margin)


def reduce_sample(rule, state, page, epoch):
    meta = page["snapshot"]
    if str(meta["session_id"]) != epoch:
        return "session_changed", []
    if page["truncated"] or meta.get("partial"):
        return "gap", []
    sim = meta["mission_time"]
    if sim < state.get("sim", sim):
        return "gap", []
    state.update(snapshot=meta["snapshot_id"], sim=sim, captured=meta["captured_at"])
    old = state.get("units")
    current = {}
    changes = []
    for unit in page["units"]:
        key = str(unit["unit"]["id"])
        if key in current or not unit["instance_id"]:
            return "ambiguous", []
        prev = (old or {}).get(key)
        value = measure(rule, unit)
        rec = {
            "instance": unit["instance_id"],
            "name": unit["unit"]["name"],
            "value": value,
        }
        current[key] = rec

        def emit(reason, key=key, prev=prev, rec=rec):
            changes.append(
                {"reason": reason, "unit": key, "before": prev, "after": rec}
            )

        if prev and prev["instance"] != rec["instance"]:
            emit("replaced")
            prev = None
        elif not prev and old is not None:
            emit("appeared")
        before = prev.get("level") if prev else None
        now = level(rule, value, before)
        rec.update(level=now, since=prev["since"] if prev and now == before else sim)
        if now is None:
            if before is not None:
                emit("unknown")
            continue
        if prev and now == before:
            rec["reported"] = prev.get("reported", False)
        edge = "rise" if now else "fall"
        if before is not None and before != now:
            rec["edge"] = edge
        elif prev and "edge" in prev:
            rec["edge"] = prev["edge"]
        if (
            "edge" in rec
            and not rec.get("reported")
            and rule.get("edge", "either") in ("either", edge)
            and sim - rec["since"] >= rule.get("hold_s", 0)
        ):
            rec["reported"] = True
            emit(edge)
    for key, prev in (old or {}).items():
        if key not in current:
            changes.append(
                {
                    "reason": "absent_in_sample",
                    "unit": key,
                    "before": prev,
                    "after": None,
                }
            )
    state["units"] = current
    return ("sample" if changes else None), changes


def samples(rt, rule, state, epoch):
    selection = {
        k: rule[k] for k in ("unit", "group", "coalition", "category") if k in rule
    }
    if (
        not selection
        or rule.get("field") not in FIELDS
        or rule.get("edge", "either") not in ("rise", "fall", "either")
        or number(rule.get("hold_s", 0)) < 0
    ):
        reject(
            "INVALID_ARGUMENT",
            "Select a unit/group/coalition/category, supported field and edge.",
            fields=sorted(FIELDS),
        )
    result = rt.dispatch("telemetry", "latest", dict(selection, limit=32))
    if not result.ok:
        return "telemetry_unavailable", []
    page = result.data
    meta = page["snapshot"]
    if str(meta["session_id"]) != epoch:
        return "session_changed", []
    lag = time.time() - datetime.fromisoformat(meta["captured_at"]).timestamp()
    if not -1 <= lag <= number(rule.get("max_age_s", 10)):
        return "stale_sample", []
    newest = meta["snapshot_id"]
    seen = state.get("snapshot", newest - 1)
    if not 0 <= newest - seen <= 32:
        return "gap", []
    for i in range(seen + 1, newest + 1):
        item = page
        if i != newest:
            history = rt.dispatch(
                "telemetry", "snapshot", dict(selection, snapshot_id=i, limit=32)
            )
            if not history.ok:
                return "gap", []
            item = history.data
        reason, changes = reduce_sample(rule, state, item, epoch)
        if reason:
            return reason, changes
    return None, []


def wait(rt, args, request_id):
    ctl = rt.control
    key = args.get("wait_id", request_id)
    if not isinstance(key, str) or not 0 < len(key) <= 120:
        raise ValueError("Invalid wait_id")
    selection = {k: args[k] for k in ("events", "sample", "inbox") if k in args}
    if not selection:
        selection = {"events": {}}
    signature = hashlib.sha256(
        json.dumps(selection, sort_keys=True).encode()
    ).hexdigest()
    began = time.monotonic()
    until = began + max(0, min(240, number(args.get("timeout", 30))))
    with ctl.lock:
        if not ctl.epoch:
            reject("STALE_SESSION", "Attach first.")
        if key in ctl.waits or len(ctl.waits) >= 64:
            reject(
                "RESOURCE_BUSY", "Choose a different wait ID or cancel another wait."
            )
        epoch = ctl.epoch
        ident = {
            "session": epoch,
            "generation": ctl.generation,
            "resident": ctl.resident_instance_id,
            "selection": signature,
        }
        cursor = (
            deepcopy(args["cursor"]) if args.get("cursor") is not None else dict(ident)
        )
        if any(cursor.get(k) != v for k, v in ident.items()):
            reject(
                "STALE_SESSION",
                "Establish a new baseline for this selection, resident and grant.",
            )
        ctl.waits[key] = cancel = threading.Event()
    try:
        while True:
            seq = ctl.sequence
            reason = None
            changes = []
            if "events" in selection:
                filters = selection["events"]
                if set(filters) & {"limit", "ascending", "after_id"}:
                    raise ValueError("Use cursor for paging")
                high = rt.dispatch("events", "boundary")
                if not high.ok:
                    reason = "disconnected"
                elif str(high.data["session_id"]) != epoch:
                    reason = "session_changed"
                else:
                    after = cursor.setdefault("after_id", high.data["after_id"])
                    if after > high.data["after_id"]:
                        reason = "gap"
                    elif after < high.data["after_id"]:
                        page = rt.dispatch(
                            "events",
                            "query",
                            dict(filters, after_id=after, limit=32, ascending=True),
                        )
                        if not page.ok:
                            reject(page.error.code, page.error.message)
                        found = page.data["events"]
                        if any(str(e["session_id"]) != epoch for e in found):
                            reason = "session_changed"
                        elif found:
                            reason = "events"
                            changes = found
                            cursor["after_id"] = found[-1]["id"]
                        else:
                            cursor["after_id"] = high.data["after_id"]
            if not reason and "sample" in selection:
                reason, changes = samples(
                    rt, selection["sample"], cursor.setdefault("sample", {}), epoch
                )
            if not reason and "inbox" in selection:
                page = rt.connected.invoke(
                    "inbox", "list", dict(selection["inbox"], state="pending", limit=32)
                )
                changes = [
                    {
                        k: v
                        for k, v in d.items()
                        if k
                        in (
                            "delivery_id",
                            "source",
                            "first_id",
                            "last_id",
                            "count",
                            "owner",
                            "subscription_id",
                        )
                    }
                    for d in page["deliveries"]
                    if not d.get("history_only") and d["session_epoch"] == epoch
                ]
                if changes:
                    reason = "pending_input"
                elif page["gap"]:
                    reason = "gap"
            snap = ctl.snapshot()
            left = until - time.monotonic()
            if epoch != ctl.epoch:
                reason = "session_changed"
            elif (
                cancel.is_set()
                or rt.stop_event.is_set()
                or ctl.generation != ident["generation"]
            ):
                reason = "cancelled"
            elif snap.get("reachable") is False:
                reason = "disconnected"
            elif (
                not reason
                and "until_sim" in args
                and snap.get("mission_time") is not None
                and snap["mission_time"] >= number(args["until_sim"])
            ):
                reason = "sim_deadline"
            elif not reason and left <= 0:
                reason = "timeout"
            if reason:
                invalid = reason in ("session_changed", "cancelled", "gap", "ambiguous")
                return {
                    "reason": reason,
                    "wait_id": key,
                    "cursor": None if invalid else cursor,
                    "changes": [] if invalid else changes,
                    "elapsed_ms": round((time.monotonic() - began) * 1000),
                    "gap": reason == "gap",
                    "session": {
                        k: snap.get(k)
                        for k in (
                            "session_epoch",
                            "mode",
                            "muted",
                            "generation",
                            "mission_time",
                            "paused",
                            "occupied_units",
                            "age_s",
                            "in_flight",
                            "residuals",
                        )
                    },
                    "next": "session refresh"
                    if invalid
                    else "inbox claim"
                    if reason == "pending_input"
                    else "Recheck current state before action. Continue with returned cursor.",
                }
            with ctl.condition:
                ctl.condition.wait_for(
                    lambda seq=seq: seq != ctl.sequence, min(0.35, left)
                )
    finally:
        with ctl.lock:
            ctl.waits.pop(key, None)
