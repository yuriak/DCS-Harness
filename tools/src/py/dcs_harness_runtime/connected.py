"""Resident-owned inbox, subscriptions and native delivery coordination (API 1).

The facts remain in the source ledger. Only short references, receipts and
subscription cursors survive restart. No transport, credential or authority does.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import secrets
import sqlite3
import threading
import time
from collections import Counter, deque

from .result import ErrorCode, HarnessError

MAX_BATCHES = 512
MAX_SUBSCRIPTIONS = 128
PENDING = {"pending", "claimed"}
FIELDS = {
    "event_type",
    "source",
    "scope",
    "scope_id",
    "group_name",
    "coalition",
    "action",
    "interaction_id",
    "choice_id",
    "command_id",
    "since",
    "until",
    "min_id",
    "max_id",
}


def _check(condition, message, code=ErrorCode.INVALID_ARGUMENT):
    if not condition:
        raise HarnessError(code, message)


def _number(value, lo, hi, integer=True):
    _check(
        type(value) in ((int,) if integer else (float, int)) and lo <= value <= hi,
        f"Expected a number between {lo} and {hi}.",
    )
    return value


def _name(value):
    _check(
        isinstance(value, str)
        and re.fullmatch(r"[a-zA-Z0-9_][\w.:/-]{0,127}", value, re.ASCII),
        "Expected an owner, action or id with 1–128 ASCII characters.",
    )
    return value


def _pick(row, keys):
    return {k: row.get(k) for k in keys.split()}


def _id(prefix):
    return prefix + secrets.token_hex(8)


def _matches(filters, event, sequence):
    for field, value in filters.items():
        if field in {"since", "until", "min_id", "max_id"}:
            actual = sequence if field.endswith("_id") else event.get("mission_time")
            if actual is None or (
                actual < value if field in {"since", "min_id"} else actual > value
            ):
                return False
        elif event.get(field) not in (value if isinstance(value, list) else [value]):
            return False
    return True


class Connected:
    def __init__(self, runtime):
        self.runtime = runtime
        self.control = runtime.control
        self.cv = threading.Condition()
        self.bindings = {}
        self.last_disconnect = None
        self.tickets = {}
        self.subs = {}
        self.box = {}
        self.waiters = {}
        self.buffer = None
        self.inflight = set()
        self.clock = time.monotonic
        self.serial = 0
        self.closing = False
        self.db = None
        self.storage_error = None
        self.gap = False
        self.emitted = 0
        self.cancel = Counter()

    def start(self):
        with self.cv:
            path = self.runtime.context.runtime_root / "inbox.sqlite3"
            try:
                path.parent.mkdir(exist_ok=True, parents=True)
                self.db = sqlite3.connect(path, timeout=0.2, check_same_thread=False)
                self.db.execute(
                    "CREATE TABLE IF NOT EXISTS batches (id TEXT PRIMARY KEY, body TEXT NOT NULL)"
                )
                for key, raw in self.db.execute(
                    "SELECT id, body FROM batches ORDER BY rowid DESC LIMIT ?",
                    (MAX_BATCHES,),
                ).fetchall()[::-1]:
                    row = json.loads(raw)
                    # Old monotonic deadlines and claim tokens cannot be compared
                    # to this process. Preserve their last observed state as evidence.
                    row["history_only"] = True
                    if row["state"] in PENDING:
                        row["recovery"] = "read_only_after_restart"
                        if row["attempt"] == "submitted" and not row.get(
                            "transport_at"
                        ):
                            row.update(
                                attempt="unknown", reason="restart_before_receipt"
                            )
                    self.box[key] = row
            except (sqlite3.Error, OSError, ValueError, KeyError) as error:
                self.storage_error = type(error).__name__
        self.runtime.background.start("connected", "subscriptions", self._collect)
        for i in range(3):
            self.runtime.background.start("connected", f"delivery-{i}", self._worker)

    def _save(self, *rows):
        if self.buffer is not None:
            self.buffer.update((row["delivery_id"], row) for row in rows)
            return
        if self.db is not None:
            try:
                with self.db:
                    self.db.executemany(
                        "INSERT INTO batches VALUES (?,?) ON CONFLICT(id) DO UPDATE SET body=excluded.body",
                        [
                            (r["delivery_id"], json.dumps(r, allow_nan=False))
                            for r in rows
                        ],
                    )
                    self.db.execute(
                        "DELETE FROM batches WHERE rowid < (SELECT rowid FROM batches ORDER BY rowid DESC LIMIT 1 OFFSET ?)",
                        (MAX_BATCHES - 1,),
                    )
            except sqlite3.Error as exc:
                self.storage_error = type(exc).__name__
                self.gap = True
        self.cv.notify_all()

    def close(self):
        with self.cv:
            self.closing = True
            self.revoke()
            if self.db:
                self.db.close()
                self.db = None
            self.cv.notify_all()

    def revoke(self, owner=None):
        with self.cv:

            def applies(obj):
                return (
                    owner is None
                    or obj["owner"] == owner
                    or obj.get("provider") == owner
                    or obj["owner"].startswith(owner + "/")
                )

            self.tickets = {k: t for k, t in self.tickets.items() if not applies(t)}
            ids = [k for k, b in self.bindings.items() if applies(b)]
            for key in ids:
                self._disconnect(key, "revoked")
            subs = [k for k, s in self.subs.items() if applies(s)]
            for key in subs:
                self._remove(key)
            for waiter, (_, filters) in list(self.waiters.items()):
                if owner is None or applies({"owner": filters.get("owner", "")}):
                    del self.waiters[waiter]
            self.cancel[owner] += 1
            if owner is None:
                self.cancel = Counter({None: self.cancel[None]})
            self.cv.notify_all()
            return {"bindings": len(ids), "subscriptions": len(subs)}

    def _disconnect(self, key, reason):
        binding = self.bindings.pop(key, None)
        if binding:
            for sid, s in list(self.subs.items()):
                if s["binding_id"] == key:
                    self._remove(sid, reason)
            # Endpoints have no independent worker or open model session.
            self.last_disconnect = {
                "binding_id": key,
                "reason": reason,
                "at": time.time(),
            }
            try:
                binding["adapter"].unbind(binding["endpoint"])
            except Exception as exc:  # noqa: BLE001 - third-party cleanup boundary
                self.last_disconnect["cleanup_error"] = type(exc).__name__
            self.cv.notify_all()

    def _remove(self, key, reason="revoked"):
        self.subs.pop(key, None)
        for waiter, (_, filters) in list(self.waiters.items()):
            if filters.get("subscription_id") == key:
                del self.waiters[waiter]
        changed = []
        for row in self.box.values():
            if (
                not self.closing
                and not row.get("history_only")
                and row["subscription_id"] == key
                and row["state"] in PENDING
            ):
                row.update(state="revoked", reason=reason)
                changed.append(row)
        self._save(*changed)

    def _expire(self):
        now = self.clock()
        for k, t in list(self.tickets.items()):
            if now >= t["deadline"]:
                del self.tickets[k]
        for k, b in list(self.bindings.items()):
            if b["deadline"] <= now or b["session_epoch"] != self.control.epoch:
                self._disconnect(k, "expired")
        changed = []
        for row in self.box.values():
            if row.get("history_only") or row["state"] not in PENDING:
                continue
            if row["deadline"] <= now:
                row["state"] = "expired"
            elif row["state"] == "claimed" and row["lease_until"] <= now:
                row["state"] = "pending"
            else:
                continue
            changed.append(row)
        if changed:
            self._save(*changed)

    def _binding(self, args):
        b = self.bindings.get(args.get("binding_id"))
        _check(
            b
            and b["generation"] == args.get("generation")
            and b["deadline"] > self.clock()
            and b["session_epoch"] == self.control.epoch,
            "Re-pair this client session.",
            ErrorCode.STALE_BINDING,
        )
        return b

    def _visible(self, b):
        return _pick(
            b,
            "binding_id generation provider owner session_hint session_epoch state transport capabilities expires_at last_heartbeat warning endpoint_seen_at",
        )

    def snapshot(self):
        with self.cv:
            return {
                "mode": "Connected" if self.bindings else "Passive",
                "last_disconnect": self.last_disconnect,
                "attempts": dict(Counter(r["attempt"] for r in self.box.values())),
                "push_blocked": (
                    "storage_unavailable"
                    if self.storage_error
                    else "muted"
                    if self.control.muted
                    else self.control.mode
                    if self.control.mode not in {"observe", "active"}
                    else "no_current_session"
                    if not self.control.facts.get("reachable")
                    else "no_binding"
                    if not self.bindings
                    else None
                ),
                "repair": "session attach, agent probe, then pair from the interactive client",
                "bindings": [self._visible(b) for b in self.bindings.values()],
                "subscriptions": [
                    _pick(
                        s,
                        "subscription_id owner source state cursor matched merged gap last_delivery warning",
                    )
                    for s in self.subs.values()
                ],
                "pending": sum(
                    not d.get("history_only") and d["state"] in PENDING
                    for d in self.box.values()
                ),
                "historical_unfinished": sum(
                    bool(d.get("history_only")) and d["state"] in PENDING
                    for d in self.box.values()
                ),
                "expired": sum(d["state"] == "expired" for d in self.box.values()),
                "gap": self.gap,
                "storage_error": self.storage_error,
                "deliveries": [
                    _pick(
                        r,
                        "delivery_id subscription_id binding_id owner source state priority count attempt method reason received_at submitted_at claimed_at transport_at acked_at receipt operation_id history_only recovery",
                    )
                    for r in list(self.box.values())[-40:][::-1]
                ],
            }

    def invoke(self, plugin, command, args):
        try:
            if plugin == "agent" and command in {"connect", "probe"}:
                return self._connect(command, args)
            if plugin == "agent" and command == "deliver":
                with self.cv:
                    binding = self._binding(args)
                _check(
                    self.runtime.addons.module(binding["provider"])
                    is binding["adapter"],
                    "Bridge changed. Pair again.",
                    ErrorCode.STALE_BINDING,
                )
            with self.cv:
                self._expire()
                if plugin == "agent":
                    return self._agent(command, args)
                if plugin == "subscriptions":
                    return self._subscriptions(command, args)
                if plugin == "inbox":
                    return self._inbox(command, args)
                raise HarnessError(
                    ErrorCode.COMMAND_NOT_FOUND, "Unknown delivery operation."
                )
        except (TypeError, ValueError, KeyError, OverflowError, RecursionError) as exc:
            raise HarnessError(
                ErrorCode.INVALID_ARGUMENT,
                "Invalid delivery arguments.",
                details={"error": type(exc).__name__},
            ) from exc

    def _connect(self, command, args):
        if command == "probe":
            provider = _name(args["provider"])
            return self.runtime.addons.module(provider).probe(args.get("options", {}))
        with self.cv:
            ticket = self.tickets.pop(args["ticket"], None)
            _check(
                ticket and ticket["deadline"] > self.clock(),
                "Pairing expired. Request a new ticket.",
                ErrorCode.STALE_BINDING,
            )
            _check(
                ticket["client_session"] == args["client_session"]
                and ticket["session_epoch"] == self.control.epoch,
                "Client or mission changed.",
                ErrorCode.STALE_BINDING,
            )
            generation = self.control.generation
            fence = self.cancel.copy()
        module = self.runtime.addons.module(ticket["provider"])
        try:
            endpoint = module.bind(
                ticket["options"],
                ticket["client_session"],
                str(self.runtime.repository_root),
            )
            status = module.heartbeat(endpoint)
        except Exception as exc:
            raise HarnessError(
                ErrorCode.CAPABILITY_UNAVAILABLE,
                "Cannot verify interactive endpoint. Check agent probe or use Passive.",
                details={"cause": type(exc).__name__},
            ) from exc
        with self.cv:
            _check(
                not self.closing
                and self.control.generation == generation
                and self.cancel == fence
                and self.control.epoch == ticket["session_epoch"]
                and ticket["deadline"] > self.clock(),
                "Pairing was revoked.",
                ErrorCode.STALE_BINDING,
            )
            _check(
                len(self.bindings) < 16
                and not any(
                    b["provider"] == ticket["provider"]
                    and b["client_session"] == ticket["client_session"]
                    for b in self.bindings.values()
                ),
                "Disconnect an existing binding first.",
                ErrorCode.RESOURCE_BUSY,
            )
            self.serial += 1
            key = _id("b")
            b = dict(
                _pick(ticket, "owner provider session_epoch client_session"),
                binding_id=key,
                generation=self.serial,
                adapter=module,
                endpoint=endpoint,
                session_hint=hashlib.sha256(
                    ticket["client_session"].encode()
                ).hexdigest()[:10],
                secret=secrets.token_urlsafe(32),
                history=deque(),
                check_at=self.clock() + 15,
                capabilities=status["capabilities"],
                transport=status["transport"],
            )
            self._heartbeat(b, status)
            self.bindings[key] = b
            self.cv.notify_all()
            return dict(self._visible(b), credential=b["secret"], scope="observe")

    def _heartbeat(self, b, status):
        b.update(
            last_heartbeat=time.time(),
            deadline=self.clock() + 60,
            expires_at=time.time() + 60,
            state=status["state"],
            warning=status.get("warning"),
        )

    def _agent(self, command, a):
        if command == "status":
            return self.snapshot()
        if command == "pair":
            _check(
                self.control.facts.get("reachable")
                and self.control.epoch
                and self.control.epoch == a.get("session_epoch")
                and self.control.workspace_id == a["workspace_id"],
                "Check session attach and workspace.",
                ErrorCode.STALE_SESSION,
            )
            _check(isinstance(a.get("options", {}), dict), "Invalid bridge options.")
            _check(
                a.get("allow_fixed_notification") is True
                and self.control.mode in {"active", "observe"},
                "Explicit consent to fixed reminders is required.",
                ErrorCode.TRUST_REQUIRED,
            )
            _check(
                len(self.tickets) < 32,
                "Pairing capacity reached.",
                ErrorCode.RESOURCE_BUSY,
            )
            key = secrets.token_urlsafe(32)
            self.tickets[key] = {
                "provider": _name(a["provider"]),
                "owner": _name(a["owner"]),
                "session_epoch": self.control.epoch,
                "client_session": _name(a["client_session"]),
                "options": a.get("options", {}),
                "deadline": self.clock() + 60,
            }
            return {"ticket": key, "expires_in_s": 60}
        b = self._binding(a)
        if command == "disconnect":
            self._disconnect(b["binding_id"], "disconnected")
            return {"disconnected": True}
        _check(
            secrets.compare_digest(b["secret"], a.get("credential", "")),
            "Invalid endpoint credential.",
            ErrorCode.STALE_BINDING,
        )
        if command == "heartbeat":
            if a.get("keepalive") is True:
                b.update(
                    endpoint_seen_at=time.time(),
                    last_heartbeat=time.time(),
                    deadline=self.clock() + 60,
                    expires_at=time.time() + 60,
                )
                return self._visible(b)
            state = a["state"]
            _check(
                state in {"idle", "active", "approval", "unknown", "paused"},
                "Unknown native state.",
            )
            self._heartbeat(b, {"state": state})
            self.cv.notify_all()
            return self._visible(b)
        if command == "deliver":
            method = a["method"]
            _check(
                method in {"native_notification", "next_turn", "tool_boundary"}
                and b["capabilities"].get("pull"),
                "Unsupported native method.",
            )
            if a.get("confirm"):
                row = self.box.get(a["confirm"])
                _check(
                    row
                    and row["binding_id"] == b["binding_id"]
                    and row["attempt"] == "submitted"
                    and row["method"] == method
                    and self._allowed(b, row)
                    and not row.get("confirmed_at")
                    and b["state"]
                    == ("active" if method == "tool_boundary" else "idle"),
                    "Delivery cancelled or client state changed.",
                    ErrorCode.STALE_BINDING,
                )
                row["confirmed_at"] = time.time()
                self._save(row)
                return self._pointer(b, row)
            end = self.clock() + _number(a.get("timeout_s", 0), 0, 20, False)
            while True:
                b = self._binding(a)
                if (
                    method == b["transport"]
                    and b["state"] == "idle"
                    or method == "tool_boundary"
                    and b["state"] == "active"
                    and b["capabilities"].get("tool_boundary")
                ):
                    row = self._select(b)
                    if row:
                        pointer = self._pointer(b, row)
                        self._reserve(b, row, method)
                        result = b["adapter"].deliver(
                            b["endpoint"],
                            pointer,
                            method,
                            lambda b=b, row=row: self._allowed(b, row),
                        )
                        if result.get("attempt") != "submitted" or not self._allowed(
                            b, row
                        ):
                            row.update(attempt="suppressed", reason="revoked")
                            self._save(row)
                            return {"reason": "timeout"}
                        return pointer
                if self.clock() >= end:
                    return {"reason": "timeout"}
                self.cv.wait(min(0.5, max(0, end - self.clock())))
        if command == "receipt":
            row = self.box.get(a["delivery_id"])
            _check(
                row
                and row["binding_id"] == b["binding_id"]
                and row["attempt"] == "submitted",
                "Delivery no longer current.",
                ErrorCode.STALE_BINDING,
            )
            _check(
                a["result"] in {"submitted", "unknown", "failed"},
                "Unsupported transport receipt.",
            )
            row.update(attempt=a["result"], transport_at=time.time())
            self._save(row)
            return {"recorded": True}
        raise HarnessError(ErrorCode.COMMAND_NOT_FOUND, "Unknown agent command.")

    def _subscriptions(self, command, a):
        if command == "list":
            return {
                "subscriptions": [
                    dict(s)
                    for s in self.subs.values()
                    if a.get("owner", s["owner"]) == s["owner"]
                ]
            }
        _check(
            self.control.epoch and a.get("session_epoch") == self.control.epoch,
            "Attach to the current session.",
            ErrorCode.STALE_SESSION,
        )
        if a.get("binding_id") is not None:
            binding = self._binding(a)
            _check(
                a.get("owner", binding["owner"]) == binding["owner"],
                "Binding owner differs.",
                ErrorCode.STALE_BINDING,
            )
        if command == "emit":
            owner = _name(a["owner"])
            _check(
                "/" in owner
                and len(json.dumps(a.get("data"), allow_nan=False).encode()) <= 2048,
                "Emit requires an instance and up to 2 KiB.",
            )
            _name(a["action"])
            self.emitted += 1
            for s in self.subs.values():
                if s["source"] == "emit" and s["owner"] == owner:
                    self._feed(
                        s,
                        self.emitted,
                        {
                            "action": _name(a["action"]),
                            "data": a.get("data"),
                            "mission_time": self.control.mission_time,
                        },
                    )
            return {"event_id": self.emitted, "session_epoch": self.control.epoch}
        if command == "add":
            _check(
                self.control.mode in {"observe", "active"},
                "Callbacks suspended.",
                ErrorCode.WRITE_REVOKED,
            )
            owner = _name(a["owner"])
            source = a["source"]
            _check(
                source in {"events", "f10", "timer", "emit"},
                "Choose events, f10, timer or emit.",
            )
            _check(isinstance(a.get("cursor", {}), dict), "Invalid cursor.")
            filters = a.get("filter", {})
            _check(
                isinstance(filters, dict) and not set(filters) - FIELDS,
                "Unsupported filter.",
            )
            for k, v in filters.items():
                if k in {"since", "until", "min_id", "max_id"}:
                    _number(v, 0, 1e16, k.endswith("_id"))
                else:
                    values = v if isinstance(v, list) else [v]
                    _check(
                        0 < len(values) <= 32
                        and all(
                            type(item) in {str, int} and len(str(item)) <= 128
                            for item in values
                        ),
                        "Invalid filter values.",
                    )
            bid = a.get("binding_id")
            if bid is not None:
                b = self._binding(a)
                _check(
                    b["owner"] == owner,
                    "Binding owner differs.",
                    ErrorCode.STALE_BINDING,
                )
            policy = a.get("delivery", {})
            _check(
                isinstance(policy, dict)
                and policy.get("busy", "immediate")
                in {"immediate", "follow-up", "batch", "silent"}
                and policy.get("idle", "wake") in {"wake", "silent"},
                "Invalid delivery policy.",
            )
            serialized = json.dumps(a, sort_keys=True, allow_nan=False)
            _check(len(serialized) < 8192, "Subscription too large.")
            sid = "s" + hashlib.sha256(serialized.encode()).hexdigest()[:16]
            if sid in self.subs:
                return self.subs[sid].copy()
            _check(
                len(self.subs) < MAX_SUBSCRIPTIONS,
                "Subscription limit reached.",
                ErrorCode.RESOURCE_BUSY,
            )
            after = _number(a.get("cursor", {}).get("after_id", 0), 0, 2**63 - 1)
            s = {
                "owner": owner,
                "source": source,
                "subscription_id": sid,
                "session_epoch": self.control.epoch,
                "binding_id": bid,
                "generation": a.get("generation"),
                "filter": filters,
                "state": "active",
                "cursor": after,
                "matched": 0,
                "merged": 0,
                "gap": False,
                "last_delivery": None,
                "ttl_ms": _number(policy.get("ttl_ms", 15000), 100, 86400000),
                "cooldown_ms": _number(policy.get("cooldown_ms", 1000), 0, 60000),
                "per_minute": _number(policy.get("per_minute", 6), 1, 60),
                "priority": _number(policy.get("priority", 1), 0, 9),
                "busy": policy.get("busy", "immediate"),
                "idle": policy.get("idle", "wake"),
                "dedupe_key": _name(policy.get("dedupe_key", sid)),
                "transport": b["transport"] if bid else "pull_only",
                "cancel": "subscriptions remove",
            }
            if source == "timer":
                _check(
                    a.get("clock") in {"simulation", "monotonic"},
                    "Timer needs an explicit clock.",
                )
                start = (
                    self.control.mission_time
                    if a["clock"] == "simulation"
                    else self.clock()
                )
                _check(
                    start is not None,
                    "No simulation clock.",
                    ErrorCode.CAPABILITY_UNAVAILABLE,
                )
                s.update(
                    clock=a["clock"], due=start + _number(a["delay_s"], 0, 86400, False)
                )
            self.subs[sid] = s
            self.cv.notify_all()
            return s.copy()
        _check(
            command in {"pause", "resume", "remove"}
            and (a.get("subscription_id") or a.get("owner")),
            "Specify an id or owner.",
        )
        keys = [
            key
            for key, s in self.subs.items()
            if a.get("subscription_id", key) == key
            and a.get("owner", s["owner"]) == s["owner"]
            and a.get("binding_id", s["binding_id"]) == s["binding_id"]
        ]
        for key in keys:
            if command == "remove":
                self._remove(key)
            else:
                s = self.subs[key]
                if s["state"] != "complete":
                    s["state"] = "paused" if command == "pause" else "active"
        self.cv.notify_all()
        return {"affected": keys}

    def _feed(self, s, seq, event):
        if (
            s["state"] != "active"
            or s["session_epoch"] != self.control.epoch
            or seq <= s["cursor"]
        ):
            return
        s["cursor"] = seq
        if not _matches(s["filter"], event, seq):
            return
        s["matched"] += 1
        now = self.clock()
        key = s["last_delivery"]
        row = self.box.get(key)
        ref = {
            "source": s["source"],
            "session_epoch": s["session_epoch"],
            "id": seq,
            "mission_time": event.get("mission_time"),
            "received_at": event.get("received_at"),
        }
        if s["source"] == "emit":
            ref.update(action=event["action"], data=event.get("data"))
        elif s["source"] == "f10":
            ref.update(
                _pick(event, "input_id interaction_id choice_id action scope scope_id")
            )
        elif s["source"] == "events":
            ref.update(event_type=event.get("event_type"))
        if (
            row
            and row["state"] == "pending"
            and row["attempt"] == "queued"
            and row["deadline"] > now
            and now - row["created"] < s["cooldown_ms"] / 1000
        ):
            s["merged"] += 1
        else:
            if len(self.box) >= MAX_BATCHES:
                old = next(
                    (k for k, v in self.box.items() if v["state"] not in PENDING),
                    next(iter(self.box)),
                )
                evicted = self.box.pop(old)
                if evicted["state"] in PENDING:
                    self.gap = True
                    if evicted["subscription_id"] in self.subs:
                        self.subs[evicted["subscription_id"]]["gap"] = True
                if self.db:
                    try:
                        with self.db:
                            self.db.execute("DELETE FROM batches WHERE id=?", (old,))
                    except sqlite3.Error as err:
                        self.storage_error = type(err).__name__
            key = _id("d")
            s["last_delivery"] = key
            row = self.box[key] = dict(
                _pick(
                    s,
                    "source session_epoch subscription_id binding_id generation owner priority",
                ),
                delivery_id=key,
                state="pending",
                count=0,
                first_id=seq,
                refs=[],
                received_at=time.time(),
                created=now,
                deadline=now + s["ttl_ms"] / 1000,
                expires_at=time.time() + s["ttl_ms"] / 1000,
                lease_generation=0,
                attempt="queued",
                method="pull_only",
                gap=False,
                resident_instance_id=self.control.resident_instance_id,
            )
        row["count"] += 1
        row["last_id"] = seq
        if len(row["refs"]) == 10:
            row["refs"].pop(1)
            row["gap"] = True
        row["refs"].append(ref)
        self._save(row)

    def _collect(self, stop):
        while not stop.is_set():
            with self.cv:
                if self.closing:
                    return
                self._expire()
                active = [
                    s
                    for s in self.subs.values()
                    if s["state"] == "active"
                    and s["session_epoch"] == self.control.epoch
                ]
                for s in active:
                    if s["source"] == "timer":
                        now = (
                            self.clock()
                            if s["clock"] == "monotonic"
                            else self.control.mission_time
                        )
                        if now is not None and now >= s["due"]:
                            self._feed(
                                s,
                                s["cursor"] + 1,
                                {
                                    "mission_time": self.control.mission_time,
                                    "action": "timer",
                                },
                            )
                            s["state"] = "complete"
            for source in ("events", "f10"):
                group = [s for s in active if s["source"] == source]
                if not group:
                    continue
                try:
                    if source == "events":
                        response = self.runtime.dispatch(
                            "events",
                            "query",
                            {
                                "ascending": True,
                                "after_id": min(s["cursor"] for s in group),
                                "limit": 256,
                            },
                        )
                    else:
                        response = self.runtime.dispatch(
                            "f10", "recent", {"limit": 100, "pending_only": False}
                        )
                    if not response.ok:
                        raise HarnessError(
                            ErrorCode.CAPABILITY_UNAVAILABLE, "Source unavailable."
                        )
                    records = (
                        response.data["events"]
                        if source == "events"
                        else response.data["inputs"][::-1]
                    )
                    for s in group:
                        with self.cv:
                            if self.subs.get(s["subscription_id"]) is not s:
                                continue
                            s["warning"] = None
                            if (
                                source == "f10"
                                and len(records) == 100
                                and records[0]["event_id"] > s["cursor"]
                            ):
                                s["gap"] = True
                            self.buffer = {}
                            try:
                                for raw in records:
                                    if str(raw["session_id"]) != s["session_epoch"]:
                                        continue
                                    if source == "events":
                                        self._feed(s, raw["id"], raw)
                                    else:
                                        event = raw.copy()
                                        prefix = s["owner"].replace("/", ":") + ":"
                                        if not event["interaction_id"].startswith(
                                            prefix
                                        ):
                                            continue
                                        for key in (
                                            "action",
                                            "interaction_id",
                                            "choice_id",
                                            "command_id",
                                        ):
                                            if event.get(key):
                                                event[key] = event[key].removeprefix(
                                                    prefix
                                                )
                                        event["scope_id"] = event.get(
                                            "group_id", event.get("coalition")
                                        )
                                        self._feed(s, event["event_id"], event)
                            finally:
                                buffered, self.buffer = self.buffer, None
                                if buffered:
                                    self._save(
                                        *(
                                            row
                                            for key, row in buffered.items()
                                            if key in self.box
                                        )
                                    )
                except Exception as error:  # noqa: BLE001 - independent collector boundary
                    with self.cv:
                        for s in group:
                            s["warning"] = type(error).__name__
            stop.wait(0.25)

    def _inbox(self, command, a):
        bid = a.get("binding_id")
        if bid is not None:
            self._binding(a)
        if command == "ack":
            r = self.box.get(a["delivery_id"])
            _check(
                r
                and r["binding_id"] == bid
                and not r.get("history_only")
                and r["lease_generation"] == a["lease_generation"]
                and r["state"] in {"claimed", "acked"}
                and r["session_epoch"] == self.control.epoch,
                "Expired lease or stale delivery.",
                ErrorCode.EXPIRED,
            )
            if r["state"] == "claimed":
                _check(
                    a["receipt"] in {"handled", "ignored", "expired", "human"},
                    "Unknown receipt.",
                )
                r.update(
                    receipt=a["receipt"],
                    state="acked",
                    acked_at=time.time(),
                    operation_id=_name(a["operation_id"])
                    if a.get("operation_id")
                    else None,
                )
                self._save(r)
            return _pick(r, "delivery_id receipt acked_at operation_id")
        if command == "cancel":
            self.cancel[bid or "passive"] += 1
            self.cv.notify_all()
            return {"cancelled": True}
        _check(command in {"claim", "wait", "list"}, "Unknown inbox command.")
        limit = _number(a.get("limit", 10), 1, 50)
        lease = _number(a.get("lease_s", 20), 1, 120)
        epoch = self.control.epoch
        cancellation = (
            self.cancel[None],
            self.cancel[bid or "passive"],
            self.control.generation,
        )
        _check(
            command == "list" or (epoch and epoch == a.get("session_epoch")),
            "Supply the current session_epoch.",
            ErrorCode.STALE_SESSION,
        )
        end = self.clock() + (
            _number(a.get("timeout_s", 30), 0, 240, False) if command == "wait" else 0
        )
        waiter = _id("w")
        if command == "wait":
            _check(
                len(self.waiters) < 64,
                "Too many concurrent waiters.",
                ErrorCode.RESOURCE_BUSY,
            )
            self.waiters[waiter] = (
                bid,
                {
                    k: a[k]
                    for k in ("owner", "subscription_id", "delivery_id")
                    if k in a
                },
            )
        try:
            while True:
                self._expire()
                cancelled = (
                    self.closing
                    or (command == "wait" and waiter not in self.waiters)
                    or cancellation
                    != (
                        self.cancel[None],
                        self.cancel[bid or "passive"],
                        self.control.generation,
                    )
                    or (bid and bid not in self.bindings)
                )
                if command != "list" and (cancelled or epoch != self.control.epoch):
                    return {
                        "reason": "session_changed"
                        if epoch != self.control.epoch
                        else "cancelled",
                        "deliveries": [],
                    }
                rows = [
                    r
                    for r in self.box.values()
                    if (r["binding_id"] == bid or (command == "list" and bid is None))
                    and (
                        command == "list"
                        or (
                            not r.get("history_only")
                            and epoch == r["session_epoch"]
                            and r["state"] == "pending"
                        )
                    )
                    and all(
                        a.get(k, r[k]) == r[k]
                        for k in ("owner", "subscription_id", "delivery_id", "state")
                    )
                ]
                if rows or self.clock() >= end:
                    break
                self.cv.wait(min(0.5, max(0, end - self.clock())))
            selected = rows[::-1][:limit] if command == "list" else rows[:limit]
            if command != "list":
                for row in selected:
                    row.update(
                        state="claimed",
                        lease_until=self.clock() + lease,
                        claimed_at=time.time(),
                        lease_generation=row["lease_generation"] + 1,
                    )
                    if row["attempt"] == "queued":
                        row.update(attempt="suppressed", reason="consumer_claimed")
                if selected:
                    self._save(*selected)
            return {
                "reason": "ready"
                if rows
                else "timeout"
                if command == "wait"
                else "empty",
                "deliveries": [r.copy() for r in selected],
                "gap": self.gap or any(r["gap"] for r in selected),
                "pending": sum(
                    not r.get("history_only") and r["state"] == "pending" for r in rows
                ),
                "historical_unfinished": sum(
                    bool(r.get("history_only")) and r["state"] in PENDING for r in rows
                ),
                "cursor": min(
                    (
                        r["first_id"]
                        for r in self.box.values()
                        if r["state"] in PENDING
                        and not r.get("history_only")
                        and (r["binding_id"] == bid or command == "list" and not bid)
                        and all(
                            a.get(k, r[k]) == r[k] for k in ("owner", "subscription_id")
                        )
                    ),
                    default=None,
                ),
            }
        finally:
            self.waiters.pop(waiter, None)

    def _allowed(self, b, row):
        return (
            not self.closing
            and self.storage_error is None
            and self.control.mode in {"observe", "active"}
            and self.control.facts.get("reachable") is True
            and not self.control.muted
            and self.bindings.get(b["binding_id"]) is b
            and b["deadline"] > self.clock()
            and b["session_epoch"] == self.control.epoch
            and not row.get("history_only")
            and row["state"] == "pending"
            and row["deadline"] > self.clock()
            and self.box.get(row["delivery_id"]) is row
            and not any(
                bid == b["binding_id"] and all(row[k] == v for k, v in filters.items())
                for bid, filters in self.waiters.values()
            )
            and self.subs.get(row["subscription_id"], {}).get("state")
            in {"active", "complete"}
        )

    def _select(self, b):
        now = self.clock()
        while b["history"] and now - b["history"][0] >= 60:
            b["history"].popleft()
        if b["state"] not in {"active", "idle"} or b["binding_id"] in self.inflight:
            return None
        for r in sorted(self.box.values(), key=lambda d: -d["priority"]):
            if (
                r["binding_id"] != b["binding_id"]
                or r["attempt"] != "queued"
                or not self._allowed(b, r)
            ):
                continue
            s = self.subs[r["subscription_id"]]
            if now - r["created"] < min(0.05, s["ttl_ms"] / 2000):
                continue
            if len(b["history"]) >= s["per_minute"]:
                r["reason"] = "rate_limited"
                continue
            if (
                b["state"] == "active"
                and s["busy"] != "immediate"
                or b["state"] == "idle"
                and s["idle"] == "silent"
            ):
                r["reason"] = "delivery_policy"
                continue
            if (
                now - b.get("cooldowns", {}).get(s["dedupe_key"], -math.inf)
                < s["cooldown_ms"] / 1000
            ):
                r["reason"] = "cooldown"
                continue
            return r
        return None

    def _reserve(self, b, row, method):
        b["history"].append(self.clock())
        s = self.subs[row["subscription_id"]]
        b["cooldowns"] = {
            k: v for k, v in b.get("cooldowns", {}).items() if self.clock() - v < 60
        }
        b["cooldowns"][s["dedupe_key"]] = self.clock()
        row.update(
            attempt="submitted", method=method, submitted_at=time.time(), reason=None
        )
        self._save(row)
        _check(
            not self.storage_error,
            "Inbox storage unavailable.",
            ErrorCode.CAPABILITY_UNAVAILABLE,
        )

    def _pointer(self, b, row):
        return dict(
            _pick(row, "binding_id generation delivery_id priority count expires_at"),
            text=f"[DCS] Inbox {b['binding_id']}/{row['delivery_id']} ({row['count']}). Check current session before acting.",
        )

    def _worker(self, stop):
        while not stop.is_set():
            with self.cv:
                if self.closing:
                    return
                work = None
                for key, b in self.bindings.items():
                    if (
                        b["capabilities"].get("pull")
                        or key in self.inflight
                        or b.get("next_try", 0) > self.clock()
                    ):
                        continue
                    row = self._select(b)
                    if row or b["check_at"] <= self.clock():
                        self.inflight.add(key)
                        work = (key, b, row)
                        break
                if not work:
                    self.cv.wait(0.10)
                    continue
            key, b, row = work
            try:
                if self.runtime.addons.module(b["provider"]) is not b["adapter"]:
                    raise PermissionError("Bridge needs fresh pairing")
                status = b["adapter"].heartbeat(b["endpoint"])
                with self.cv:
                    if self.bindings.get(key) is not b or self.clock() >= b["deadline"]:
                        continue
                    self._heartbeat(b, status)
                    b["check_at"] = self.clock() + 15
                    if not row or not self._allowed(b, row):
                        continue
                    s = self.subs[row["subscription_id"]]
                    if (
                        status["state"] == "active"
                        and s["busy"] == "immediate"
                        and b["capabilities"]["busy_steer"]
                    ):
                        method = "native_steer"
                    elif (
                        status["state"] == "idle"
                        and s["idle"] == "wake"
                        and b["capabilities"]["idle_wake"]
                    ):
                        method = "native_start"
                    else:
                        row["reason"] = "endpoint_not_ready"
                        b["next_try"] = self.clock() + 1
                        continue
                    self._reserve(b, row, method)
                    pointer = self._pointer(b, row)
                    expected = self.control.generation

                def current(expected=expected, b=b, row=row):
                    with self.cv:
                        return expected == self.control.generation and self._allowed(
                            b, row
                        )

                result = b["adapter"].deliver(b["endpoint"], pointer, method, current)
                with self.cv:
                    attempt = result.get("attempt")
                    if attempt not in {
                        "accepted",
                        "submitted",
                        "unknown",
                        "failed",
                        "suppressed",
                    }:
                        attempt = "unknown"
                    row.update(
                        attempt=attempt,
                        reason=result.get("reason"),
                        turn_id=result.get("turn_id"),
                        transport_at=time.time(),
                    )
                    self._save(row)
            except Exception as exc:  # noqa: BLE001 - isolate faulty external transport
                with self.cv:
                    b.update(
                        state="unknown",
                        warning=type(exc).__name__,
                        check_at=self.clock() + 5,
                    )
                    if row and row["attempt"] == "submitted":
                        row.update(attempt="unknown", reason=type(exc).__name__)
                        self._save(row)
            finally:
                with self.cv:
                    self.inflight.discard(key)
                    self.cv.notify_all()
