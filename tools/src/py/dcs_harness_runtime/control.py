"""Session evidence, interruptible reads and revocable write tickets."""

import hashlib
import json
import math
import re
import threading
import time
import uuid
from contextvars import ContextVar
from .grpc_support import GrpcSupport
from .result import ErrorCode, HarnessError

ticket = ContextVar("write_ticket", default=None)
KEY = re.compile(r"[A-Za-z0-9][\w.:-]{0,119}", re.ASCII)


def reject(code, message, **details):
    raise HarnessError(ErrorCode(code), message, details=details)


def online_write(plugin, command, args):
    if plugin == "grpc" and command == "call":
        # Only generated, pinned read methods are exempt from write control.
        method = args.get("method") or (args.get("_", []) + ["", ""])[1]
        return method not in READ_METHODS
    return plugin == "lua" or (
        plugin == "f10" and command not in {"status", "recent", "ack"}
    )


READ_METHODS = frozenset(
    [
        "Get",
        "GetAbsoluteTime",
        "GetAirbases",
        "GetBallisticsCount",
        "GetBannedPlayers",
        "GetBullseye",
        "GetClients",
        "GetDescriptor",
        "GetDetectedTargets",
        "GetDrawArgumentValue",
        "GetGroups",
        "GetHealth",
        "GetMagneticDeclination",
        "GetMarkPanels",
        "GetMissionDescription",
        "GetMissionFilename",
        "GetMissionName",
        "GetMissionStatus",
        "GetPaused",
        "GetPlayerName",
        "GetPlayerUnits",
        "GetPlayers",
        "GetPosition",
        "GetRadar",
        "GetRealTime",
        "GetScenarioCurrentTime",
        "GetScenarioStartTime",
        "GetSensors",
        "GetSessionId",
        "GetStaticObjects",
        "GetTemperatureAndPressure",
        "GetTheatre",
        "GetTime",
        "GetTimeZero",
        "GetTransform",
        "GetUnitType",
        "GetUnits",
        "GetUserFlag",
        "GetVersion",
        "GetWind",
        "GetWindWithTurbulence",
        "IsMultiplayer",
        "IsServer",
    ]
)


class Control:
    def __init__(self, runtime):
        self.runtime = runtime
        self.workspace_id = hashlib.sha256(
            str(runtime.repository_root).encode()
        ).hexdigest()[:20]
        self.resident_instance_id = uuid.uuid4().hex
        self.mode, self.generation, self.epoch = "observe", 0, None
        self.muted = False
        self.granted_epoch = None
        self.attached = None
        self.input_boundary = None
        self.transition = {}
        self.player_controls = {}
        self.mission_time = None
        self.lock = threading.RLock()
        self.observe_lock = threading.Lock()
        self.condition = threading.Condition(self.lock)
        self.waits = {}
        self.facts = {}
        self.operations = {}
        self.sequence = 0
        self.criteria = {}
        self.journal = runtime.context.runtime_root / "operations.jsonl"
        self.pending = set()
        if runtime.mode == "resident" and self.journal.exists():
            with self.journal.open(encoding="utf8") as records:
                for line in records:
                    row = json.loads(line)
                    if row["effect"] == "in_flight":
                        row["effect"] = "unknown"
                    self.operations[row["operation_id"]] = row

    def signal(self):
        with self.condition:
            self.sequence += 1
            self.condition.notify_all()

    def rpc(self, service, method, **args):
        return GrpcSupport(self.runtime.context).call(
            service, method, args, timeout=1.0
        )

    def identify(self):
        sid = self.rpc("MissionService", "GetSessionId").get("session_id")
        if not str(sid).isdigit() or int(sid) <= 0:
            reject("STALE_SESSION", "No live mission identity. Attach again.")
        return str(sid)

    def observe(self, args=None, *, attach=False):
        requested_generation = self.generation
        with self.observe_lock:
            if args is None or (attach and not args and self.attached):
                args = self.criteria
            units = args.get("units", [])
            libs = args.get("libraries", [])
            if (
                not isinstance(units, list)
                or len(units) > 12
                or not all(isinstance(x, str) and x for x in units)
                or not isinstance(libs, list)
                or not all(x in ("mist", "moose") for x in libs)
                or not isinstance(args.get("expect", {}), dict)
            ):
                reject(
                    "INVALID_ARGUMENT",
                    "Use up to twelve unit names, mist/moose libraries and an expect object.",
                )
            if attach and self.mode == "paused":
                reject(
                    "WRITE_REVOKED",
                    "Resume the original attachment or take over before attaching again.",
                )
            try:
                sid = self.identify()
                values = {
                    "reachable": True,
                    "checked_at": time.time(),
                    "unavailable": [],
                    "profile": self.runtime.context.environment.get(
                        "host_paths", {}
                    ).get("profile"),
                    "process_marker": None,
                    "file_digest_verified": False,
                }
                for key, service, method, field in [
                    ("mission_time", "TimerService", "GetTime", "time"),
                    ("paused", "HookService", "GetPaused", "paused"),
                    ("mission", "HookService", "GetMissionName", "name"),
                    ("theatre", "WorldService", "GetTheatre", "theatre"),
                ]:
                    try:
                        values[key] = self.rpc(service, method)[field]
                    except (HarnessError, KeyError):
                        values["unavailable"].append(key)
                # Observe unit identities without collecting account names or network addresses.
                # The pinned hook subtracts one from the enum without a special
                # case for ALL. Query concrete coalitions to avoid DCS side -1.
                occupied = []
                for side in ("COALITION_RED", "COALITION_BLUE", "COALITION_NEUTRAL"):
                    try:
                        response = self.rpc(
                            "CoalitionService", "GetPlayerUnits", coalition=side
                        )
                        occupied.extend(response.get("units", []))
                    except HarnessError:
                        values["unavailable"].append("occupied_units." + side)
                values["occupied_units"] = [
                    {k: unit.get(k) for k in ("id", "name", "type", "coalition")}
                    for unit in occupied[:32]
                ]
                values["occupied_truncated"] = len(occupied) > 32
                try:
                    filename = self.rpc("HookService", "GetMissionFilename").get(
                        "name", ""
                    )
                    values["mission_file"] = (
                        filename.replace(chr(92), "/").rsplit("/", 1)[-1] or None
                    )
                except HarnessError:
                    values["unavailable"].append("mission_file")
                if "logs" in self.runtime.status()["plugins"]:
                    logs = self.runtime.dispatch("logs", "status")
                    if logs.ok:
                        dcs = logs.data.get("sources", {}).get("dcs", {})
                        if dcs.get("state") == "following" and dcs.get("mirror_path"):
                            values["process_marker"] = hashlib.sha256(
                                dcs["mirror_path"].encode()
                            ).hexdigest()[:16]
                            values["marker_basis"] = "log_mirror_epoch"
                values["units"] = {}
                values["unit_identity"] = {}
                for name in args.get("units", [])[:12]:
                    try:
                        unit = self.rpc("UnitService", "Get", name=name).get("unit")
                        values["units"][name] = bool(unit and unit.get("name") == name)
                        if unit:
                            values["unit_identity"][name] = {
                                key: unit.get(key)
                                for key in ("id", "name", "type", "coalition")
                            }
                    except HarnessError:
                        values["units"][name] = False
                if args.get("libraries"):
                    from .lua_support import LuaSupport

                    try:
                        values["libraries"] = LuaSupport(self.runtime.context).eval(
                            "return {mist=mist~=nil and type(mist.dynAdd)=='function', moose=BASE~=nil and GROUP~=nil and SPAWN~=nil and _DATABASE~=nil}",
                            timeout=1,
                        )["result"]
                        if not isinstance(values["libraries"], dict):
                            values["libraries"] = {}
                            values["unavailable"].append("eval_result")
                    except HarnessError:
                        values["libraries"] = {}
                        values["unavailable"].append("eval")
                if sid != self.identify():
                    reject("STALE_SESSION", "Mission changed during observation.")
                values["ready"] = bool(
                    values.get("mission")
                    and "mission_time" in values
                    and all(values["units"].values())
                    and all(
                        values.get("libraries", {}).get(lib)
                        for lib in args.get("libraries", [])
                    )
                    and all(
                        values.get(k) == v for k, v in args.get("expect", {}).items()
                    )
                )
            except HarnessError as exc:
                with self.lock:
                    self.facts = {
                        "reachable": False,
                        "checked_at": time.time(),
                        "reason": exc.code.value,
                        "ready": False,
                    }
                    self.mission_time = None
                    self.lose_authority()
                    self.signal()
                return self.snapshot()
            with self.lock:
                changed = sid != self.epoch
                if changed:
                    self.epoch = sid
                    self.granted_epoch = self.attached = self.input_boundary = None
                    self.player_controls.clear()
                    self.invalidate(
                        self.mode if self.mode in ("takeover", "stopped") else "observe"
                    )
                    self.runtime.connected.revoke()
                    self.runtime.addons.rotate()
                identity = (
                    sid,
                    values.get("mission"),
                    values["unit_identity"],
                    sorted(
                        values["occupied_units"],
                        key=lambda x: str(x.get("id")) + str(x.get("name")),
                    ),
                )
                same = (
                    self.attached == identity
                    and args == self.criteria
                    and values["ready"]
                )
                if (
                    attach
                    and not same
                    and requested_generation == self.generation - int(changed)
                ):
                    self.criteria = {
                        k: args[k]
                        for k in ("units", "libraries", "expect")
                        if k in args
                    }
                    if self.mode in ("takeover", "stopped", "active") or self.attached:
                        if self.mode == "active":
                            self.lose_authority()
                        else:
                            self.invalidate("observe")
                    self.attached = identity if values["ready"] else None
                elif self.attached and self.attached != identity:
                    values.update(ready=False, reason="identity_changed")
                if not values["ready"]:
                    self.lose_authority()
                self.facts = values
                self.mission_time = values.get("mission_time")
                self.signal()
            return self.snapshot()

    def lose_authority(self):
        self.attached = self.granted_epoch = None
        if self.mode in ("active", "paused"):
            self.invalidate("observe")
            self.transition = {
                "revoked": self.runtime.connected.revoke(),
                "cleanup": self.runtime.addons.interrupt("takeover"),
            }

    def can_resume(self):
        return bool(
            self.mode == "paused"
            and self.attached
            and self.granted_epoch == self.epoch
            and self.facts.get("ready")
            and 0 <= time.time() - self.facts["checked_at"] <= 30
        )

    def monitor(self, stop):
        while not stop.wait(2):
            if self.epoch:
                self.observe()

    def snapshot(self):
        with self.lock:
            return {
                **self.facts,
                "age_s": max(0, time.time() - self.facts["checked_at"])
                if self.facts.get("checked_at")
                else None,
                "attached": self.attached is not None,
                "session_epoch": self.epoch,
                "generation": self.generation,
                "workspace_id": self.workspace_id,
                "resident_instance_id": self.resident_instance_id,
                "mode": self.mode,
                "muted": self.muted,
                "can_resume": self.can_resume(),
                "transition": self.transition,
                "next": (
                    "control resume with the current workspace, resident, epoch and generation"
                    if self.can_resume() or self.mode == "observe" and self.attached
                    else "Use a new operation ID and guard"
                    if self.mode == "active"
                    else "Check control history, session attach and explicitly grant again in CLI"
                ),
                "scope": "Harness automation only. Sent requests, DCS simulation and independent Lua may continue.",
                "waits": list(self.waits),
                "in_flight": sorted(self.pending),
                "residuals": [
                    r["operation_id"]
                    for r in self.operations.values()
                    if r["effect"] == "unknown" and r["session_epoch"] == self.epoch
                ][-50:],
            }

    def invalidate(self, mode):
        self.generation += 1
        self.mode = mode
        for cancel in self.waits.values():
            cancel.set()
        self.signal()

    def command(self, command, a):
        if command == "status":
            return self.snapshot()
        if command == "history":
            with self.lock:
                epoch = a.get("session_epoch", self.epoch)
                return {
                    "operations": [
                        row
                        for row in self.operations.values()
                        if row["session_epoch"] == epoch
                    ][-200:]
                }
        if command == "verify":
            return self.verify_effect(a["operation_id"])
        if command == "evidence":
            with self.lock:
                row = self.operations[a["operation_id"]]
                refs = a["evidence_refs"]
                if (
                    not refs
                    or not isinstance(refs, list)
                    or len(refs) > 10
                    or not all(isinstance(x, str) and KEY.fullmatch(x) for x in refs)
                ):
                    reject("INVALID_ARGUMENT", "Supply up to ten evidence references.")
                if (
                    row["operation_id"] in self.pending
                    or row["session_epoch"] != self.epoch
                ):
                    reject(
                        "STALE_SESSION",
                        "Report only a finished operation in the attached mission.",
                    )
                self.record(
                    {
                        **row,
                        "prior_effect": row.get("prior_effect", row["effect"]),
                        "effect": "reported",
                        "evidence_refs": refs,
                        "observed_at": time.time(),
                    }
                )
                return self.operations[a["operation_id"]]
        if command == "install":
            return self.install_controls(a)
        if command == "resume":
            with self.lock:
                self.confirm(a)
                paused = self.mode == "paused"
                grant = not paused or self.granted_epoch == self.epoch
            # Never hold the control lock across observation, package reads or RPC.
            self.observe()
            with self.lock:
                self.confirm(a)
            addons = self.runtime.addons
            if paused:
                addons.verify_paused()
                boundary = self.runtime.connected.boundary(
                    required=any(
                        h.menu
                        for h in list(addons.hosts.values())
                        if not h.revoked.is_set()
                    )
                )
            with self.lock:
                self.confirm(a)
                if paused:
                    self.input_boundary = boundary
                    self.transition = {
                        "restored": self.runtime.connected.resume(boundary),
                        "addons": addons.inventory(),
                    }
                else:
                    self.transition = {"authorized": True, "addons": addons.inventory()}
                self.granted_epoch = self.epoch if grant else None
                self.invalidate("active" if grant else "observe")
        elif command == "mute":
            enabled = a.get("muted", True) is not False
            generation = self.generation
            boundary = None if enabled else self.runtime.connected.boundary()
            with self.lock:
                if generation != self.generation:
                    reject(
                        "STALE_SESSION",
                        "Control changed while reading the mute boundary.",
                    )
                self.runtime.connected.mute(enabled, boundary)
                self.muted = enabled
                self.signal()
        elif command in ("pause", "takeover", "stop"):
            target = {"pause": "paused", "takeover": "takeover", "stop": "stopped"}[
                command
            ]
            priority = {
                "active": 0,
                "observe": 0,
                "paused": 1,
                "takeover": 2,
                "stopped": 3,
            }
            with self.lock:
                if priority[self.mode] >= priority[target]:
                    return {**self.snapshot(), **self.transition}
                self.invalidate(target)
                if target == "paused":
                    self.transition = {
                        "preserved": self.runtime.connected.pause(),
                        "addons": self.runtime.addons.pause(),
                    }
                else:
                    self.granted_epoch = self.attached = None
                    self.transition = {
                        "revoked": self.runtime.connected.revoke(),
                        "cleanup": self.runtime.addons.interrupt(command),
                    }
                result = self.transition
            if command == "stop":
                result["cleanup"]["owners"] = self.runtime.addons.finish_stop()
            return {**self.snapshot(), **result}
        else:
            reject("COMMAND_NOT_FOUND", "Unknown control command.")
        return self.snapshot()

    def confirm(self, a):
        if (
            self.mode not in ("paused", "observe")
            or not self.attached
            or any(
                a.get(k) != v
                for k, v in (
                    ("session_epoch", self.epoch),
                    ("generation", self.generation),
                    ("workspace_id", self.workspace_id),
                    ("resident_instance_id", self.resident_instance_id),
                )
            )
            or not self.facts.get("ready")
            or not 0 <= time.time() - self.facts["checked_at"] <= 30
        ):
            reject(
                "STALE_SESSION",
                "Check session status and original requirements. Attach again before issuing a new CLI grant.",
            )

    def install_controls(self, a):
        scope = {k: a[k] for k in ("scope", "group_name", "coalition") if k in a}
        prefix = (
            "safety."
            + hashlib.sha256(json.dumps(scope, sort_keys=True).encode()).hexdigest()[
                :12
            ]
        )
        guard = dict(a["guard"])
        base = guard["operation_id"]

        def add(c, values, key):
            result = self.runtime.dispatch(
                "f10",
                c,
                {**values, "guard": {**guard, "operation_id": base + "." + key}},
            )
            if not result.ok:
                reject(
                    result.error.code,
                    result.error.message,
                    **(result.error.details or {}),
                )
            return result.data["registration"]["item_id"]

        root = add("init", {**scope, "player_ping": False}, "root")
        menu = add(
            "add-menu",
            {"parent_id": root, "item_id": prefix, "name": "Player control"},
            "menu",
        )
        for choice in ("mute", "pause", "takeover", "stop"):
            ident = add(
                "add-command",
                {
                    "parent_id": menu,
                    "name": choice.title(),
                    "interaction_id": prefix,
                    "choice_id": choice,
                    "item_id": prefix + "." + choice,
                    "action": choice,
                },
                choice,
            )
            with self.lock:
                if guard["session_epoch"] == self.epoch:
                    self.player_controls[ident] = choice
        return {
            "menu": menu,
            "accepted": True,
            "effect": "unverified",
            "operation_id": base,
            "checked_at": time.time(),
            "evidence_refs": [],
        }

    def player_input(self, selection):
        with self.lock:
            if selection["session_id"] != self.epoch:
                return
            action = self.player_controls.get(selection["command_id"])
        if action:
            self.command(action, {})

    def check(self, g):
        with self.lock:
            if not self.epoch or g.get("session_epoch") != self.epoch:
                reject("STALE_SESSION", "Attach to the active session before writing.")
            if (
                self.mode != "active"
                or g.get("generation") != self.generation
                or g.get("workspace_id") != self.workspace_id
                or g.get("resident_instance_id") != self.resident_instance_id
            ):
                reject(
                    "WRITE_REVOKED",
                    "Use control resume for the current resident and renew the write guard.",
                )
            if not math.isfinite(g["deadline"]) or time.monotonic() >= g["deadline"]:
                reject("EXPIRED", "Action expired before submission.")
            if g.get("valid") and (not callable(g["valid"]) or not g["valid"]()):
                reject("WRITE_REVOKED", "Owner no longer active.")

    def preflight(self, g):
        self.check(g)
        if g.get("unit_id") is not None and not g.get("unit"):
            reject("INVALID_ARGUMENT", "Supply unit with unit_id.")
        if g.get("unit"):
            unit = self.rpc("UnitService", "Get", name=g["unit"]).get("unit")
            if (
                not unit
                or g.get("unit_id") is not None
                and unit.get("id") != g["unit_id"]
            ):
                reject(
                    "STALE_SESSION",
                    "Expected unit missing or replaced. Recheck identity.",
                )
        if self.identify() != self.epoch:
            reject("STALE_SESSION", "Upstream session changed. Reattach.")
        self.check(g)

    def record(self, row):
        self.journal.parent.mkdir(parents=True, exist_ok=True)
        with self.journal.open("a", encoding="utf8") as f:
            f.write(json.dumps(row, allow_nan=False) + "\n")
            f.flush()
            import os

            os.fsync(f.fileno())
        self.operations[row["operation_id"]] = row

    def verify_effect(self, op):
        """Read the bound postcondition. Preserve the submission receipt and unknowns."""
        with self.lock:
            row = self.operations[op]
            generation = self.generation
            epoch = self.epoch
            if (
                not epoch
                or row["session_epoch"] != epoch
                or row.get("resident") != self.resident_instance_id
                or row["generation"] != generation
                or op in self.pending
            ):
                reject(
                    "STALE_SESSION",
                    "Verify a finished operation in the same resident, session and generation.",
                )
            expected = row.get("postcondition")
            if not expected:
                reject(
                    "CAPABILITY_UNAVAILABLE",
                    "No automatic check for this operation. Attach independent evidence.",
                )
        actual = None
        status = "unknown"
        try:
            if self.identify() != epoch:
                reject("STALE_SESSION", "Upstream session changed.")
            if expected["kind"] == "flag":
                actual = self.rpc(
                    "TriggerService", "GetUserFlag", flag=expected["flag"]
                ).get("value", 0)
                if type(actual) is int:
                    status = "observed" if actual == expected["value"] else "different"
            else:
                unit = self.rpc("UnitService", "Get", name=expected["unit"]).get("unit")
                if unit:
                    actual = unit.get("id")
                    if actual is not None:
                        status = (
                            "same_instance"
                            if actual == expected["unit_id"]
                            else "replaced"
                        )
            if self.identify() != epoch:
                reject("STALE_SESSION", "Upstream session changed.")
        except HarnessError as exc:
            if exc.code == ErrorCode.STALE_SESSION:
                raise
            status = "unknown"
        check = dict(
            expected=expected,
            actual=actual,
            status=status,
            checked_at=time.time(),
            causality="unverified",
        )
        with self.lock:
            if (
                self.generation != generation
                or self.epoch != epoch
                or self.operations[op] is not row
            ):
                reject("STALE_SESSION", "Observation superseded.")
            self.record(dict(row, observation=check))
        return dict(operation_id=op, submission=row["effect"], observation=check)

    def write(self, plugin, command, args, call):
        guard = args.pop("guard", {})
        if not isinstance(guard, dict):
            reject("INVALID_ARGUMENT", "Supply a guard object.")
        guard = dict(guard)
        guard.pop("sent", None)
        op = guard.get("operation_id", "")
        if not isinstance(op, str) or not KEY.fullmatch(op):
            reject("INVALID_ARGUMENT", "A unique guard.operation_id is required.")
        for field in ("ttl_ms", "expires_at", "deadline"):
            if field in guard and (
                type(guard[field]) not in (int, float)
                or not math.isfinite(guard[field])
            ):
                reject(
                    "INVALID_ARGUMENT", "Deadlines must be finite numbers.", field=field
                )
        deadline = time.monotonic() + min(guard.get("ttl_ms", 15000), 300000) / 1000
        guard["deadline"] = min(deadline, guard.get("deadline", deadline))
        if "expires_at" in guard:
            guard["deadline"] = min(
                guard["deadline"], time.monotonic() + guard["expires_at"] - time.time()
            )
        self.preflight(guard)
        row = {
            "operation_id": op,
            "expected_unit": guard.get("unit"),
            "expected_unit_id": guard.get("unit_id"),
            "owner": guard.get("owner", "local"),
            "generation": self.generation,
            "session_epoch": self.epoch,
            "operation": plugin + "." + command,
            "target": str(
                args.get("method", args.get("item_id", guard.get("unit", "")))
            )[:120],
            "sent": None,
            "accepted": None,
            "effect": "in_flight",
            "evidence_refs": [],
            "checked_at": time.time(),
        }
        request = args.get("request")
        row["resident"] = self.resident_instance_id
        if guard.get("unit") and guard.get("unit_id") is not None:
            row["postcondition"] = dict(
                kind="identity", unit=guard["unit"], unit_id=guard["unit_id"]
            )
        elif (
            plugin == "grpc"
            and args.get("method") == "SetUserFlag"
            and isinstance(request, dict)
            and isinstance(request.get("flag"), str)
            and len(request["flag"]) <= 128
            and type(request.get("value")) is int
        ):
            row["postcondition"] = dict(
                kind="flag", flag=request["flag"], value=request["value"]
            )
        with self.lock:
            if op in self.operations:
                reject(
                    "RESOURCE_BUSY",
                    "Operation ID already used. Inspect control history.",
                    previous=self.operations[op],
                )
            self.check(guard)
            self.record(row)
            self.pending.add(op)
        token = ticket.set((self, guard))
        try:
            data = call()
            row = {
                **row,
                "sent": bool(guard.get("sent")),
                "accepted": True,
                "effect": "unverified",
            }
            return {**(data if isinstance(data, dict) else {"value": data}), **row}
        except Exception as exc:
            if not guard.get("sent") and isinstance(exc, HarnessError):
                row = {**row, "sent": False, "accepted": False, "effect": "not_sent"}
                raise
            row = {**row, "sent": guard.get("sent"), "effect": "unknown"}
            reject(
                "EFFECT_UNKNOWN",
                "Re-observe before another operation.",
                operation_id=op,
                sent=guard.get("sent", "unknown"),
                retry_safe=False,
                cause=type(exc).__name__,
            )
        finally:
            ticket.reset(token)
            with self.lock:
                self.pending.discard(op)
                self.record({**row, "finished_at": time.time()})

    def wait(self, command, a, request_id):
        key = a.pop("wait_id", request_id)
        with self.lock:
            if command == "cancel":
                if key in self.waits:
                    self.waits[key].set()
                self.signal()
                return {"cancelled": key in self.waits}
            if key in self.waits or len(self.waits) >= 64:
                reject("RESOURCE_BUSY", "Wait ID in use or capacity reached.")
            cancel = threading.Event()
            self.waits[key] = cancel
        try:
            epoch = a.pop("session_epoch", self.epoch)
            cursor = a.setdefault("after_id", 0)
            cutoff = time.monotonic() + max(0, min(240, float(a.pop("timeout", 30))))
            a["ascending"] = True

            def finish(reason, events=None):
                return {
                    "reason": reason,
                    "events": events or [],
                    "session_epoch": self.epoch,
                    "after_id": events[-1]["id"] if events else cursor,
                    "gap": reason == "gap",
                    "wait_id": key,
                }

            while True:
                seq = self.sequence
                if epoch != self.epoch:
                    return finish("session_changed")
                if cancel.is_set() or self.runtime.stop_event.is_set():
                    return finish("cancelled")
                status = self.runtime.dispatch("events", "status")
                if not status.ok or not status.data.get("session_id"):
                    return finish("disconnected")
                if str(status.data["session_id"]) != epoch:
                    return finish("session_changed")
                page = self.runtime.dispatch("events", "query", a)
                if not page.ok:
                    reject(page.error.code, page.error.message)
                events = page.data["events"]
                if epoch != self.epoch or any(
                    str(e["session_id"]) != epoch for e in events
                ):
                    return finish("session_changed")
                if cancel.is_set():
                    return finish("cancelled")
                if events:
                    return finish("events", events)
                if cursor > status.data["stored_events"]:
                    latest = self.runtime.dispatch("events", "recent", {"limit": 1})
                    if latest.ok and cursor > next(
                        (e["id"] for e in latest.data["events"]), 0
                    ):
                        return finish("gap")
                if status.data["stream"] != "connected":
                    return finish("disconnected")
                left = cutoff - time.monotonic()
                if left <= 0:
                    return finish("timeout")
                with self.condition:
                    self.condition.wait_for(
                        lambda seq=seq: self.sequence != seq, min(0.5, left)
                    )
        finally:
            with self.lock:
                self.waits.pop(key, None)
