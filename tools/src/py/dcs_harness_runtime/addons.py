"""Local package index and the public, owner-bound host API."""

from contextvars import ContextVar, copy_context
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import types
from pathlib import Path

from setup_support.outputs import write_json
from .control import online_write, reject
from .result import HarnessError
from .packages import MANIFEST, pack, read_tree, snapshot, validate

BUILTINS = {
    "live." + p: p for p in ("grpc", "lua", "events", "telemetry", "f10", "logs", "geo")
}
BUILTINS.update(
    {
        "mission.inspect": "mission",
        "mission.diff": "mission",
        "mission.pydcs": "mission",
        "catalog": "catalog",
        "geo": "geo",
        "evidence.events": "events",
        "agent.notify": "agent",
        "workspace": "mission",
        "evidence.debrief": "debrief",
        "live.session": "session",
    }
)


class Addons:
    def __init__(self, runtime):
        self.runtime = runtime
        self.root = runtime.context.runtime_root / "addons"
        self.path = self.root / "index.json"
        self.records = (
            json.loads(self.path.read_text(encoding="utf8"))
            if self.path.exists()
            else {}
        )
        self.modules = {}
        self.hosts = {}
        self.leases = {}
        self.lock = threading.RLock()
        self.residuals = {}
        self.shared = set()

        self.process_slots = threading.BoundedSemaphore(8)

    def save(self):
        write_json(self.path, self.records)

    def rotate(self):
        for host in list(self.hosts.values()):
            if not host.managed:
                continue
            host.menu = None
            host.revoked.set()
            self.runtime.background.signal_plugin(host.owner)
        for i, mod in list(self.modules.items()):
            if getattr(mod, "PLUGIN_RUNTIME", None) == "resident":
                self.records[i]["state"] = "restart_required"
        for owner, host in list(self.hosts.items()):
            if host.revoked.is_set():
                self.residuals.pop(owner, None)
                self.hosts.pop(owner, None)
                self.release(owner)

    def inventory(self):
        hosts = list(self.hosts.values())
        return {
            "preserved": [h.owner for h in hosts if not h.revoked.is_set()],
            "menus": [h.owner for h in hosts if h.menu],
            "in_flight": [h.owner for h in hosts if h.processes or h.running],
            "leases": len(self.leases),
            "review": dict(self.residuals),
        }

    def pause(self):
        for host in list(self.hosts.values()):
            if (
                host.managed
                and not getattr(self.modules.get(host.key), "PAUSE_SAFE", False)
                and (
                    host.running
                    or host.processes
                    or any(
                        t["alive"]
                        for t in self.runtime.background.status(host.owner).values()
                    )
                )
            ):
                host.revoked.set()
                self.runtime.background.signal_plugin(host.owner)
                self.residuals[host.owner] = "restart_required"
        return self.inventory()

    def verify_paused(self):
        for host in list(self.hosts.values()):
            if not host.managed or host.revoked.is_set():
                continue
            try:
                self.verify(host.key)
            except (KeyError, OSError, ValueError, HarnessError):
                host.revoked.set()
                self.runtime.background.signal_plugin(host.owner)
                self.runtime.connected.revoke(host.owner)
                self.residuals[host.owner] = "trust_changed"

    def interrupt(self, command):
        interrupted = []
        for host in list(self.hosts.values()):
            if not host.managed:
                continue
            host.revoked.set()
            interrupted.append(host.owner)
            self.runtime.background.signal_plugin(host.owner)
            self.residuals[host.owner] = (
                "cleanup_required" if host.menu else "interrupted"
            )
        return {
            "interrupted": interrupted,
            **self.inventory(),
            "independent_lua": "Use the package exit action or reload the mission if cleanup cannot be confirmed.",
        }

    def release(self, owner):
        for name, holders in list(self.leases.items()):
            holders.discard(owner)
            if not holders:
                self.leases.pop(name, None)
                self.shared.discard(name)

    def finish_stop(self):
        deadline = time.monotonic() + 0.25
        results = {}
        for host in list(self.hosts.values()):
            owner = host.owner
            if not host.revoked.is_set():
                continue
            self.runtime.background.join_plugin(
                owner, max(0, deadline - time.monotonic())
            )
            if (
                host.running
                or host.processes
                or any(
                    t["alive"] for t in self.runtime.background.status(owner).values()
                )
            ):
                results[owner] = "restart_required"
            elif host.menu or host.state is not None:
                results[owner] = "cleanup_required"
            elif self.lock.acquire(timeout=max(0, deadline - time.monotonic())):
                try:
                    if self.hosts.get(owner) is host:
                        self.release(owner)
                        self.hosts.pop(owner)
                        self.residuals.pop(owner, None)
                    results[owner] = "stopped"
                finally:
                    self.lock.release()
            else:
                results[owner] = "cleanup_required"
            if results[owner] != "stopped" and self.hosts.get(owner) is host:
                self.residuals[owner] = results[owner]
        return results

    def plan(self, key, choices=None):
        choices = choices or {}
        order = []
        providers = {}

        def visit(name, stack):
            if name in stack:
                reject("ADDON_INCOMPATIBLE", "Dependency cycle.", cycle=stack + [name])
            if name in order:
                return
            if name not in self.records:
                reject("CAPABILITY_UNAVAILABLE", "Import this Addon first.", id=name)
            manifest = self.records[name]["manifest"]
            for cap in manifest.get("requires", []):
                if cap in BUILTINS and cap not in choices:
                    providers[cap] = "core"
                    continue
                candidates = [
                    i
                    for i, r in self.records.items()
                    if cap in r["manifest"]["provides"] or cap == i
                ]
                active = [i for i in candidates if self.records[i]["enabled"]]
                selected = (
                    choices.get(cap) or (active or candidates)[0]
                    if len(active or candidates) == 1
                    else choices.get(cap)
                )
                if selected not in candidates:
                    reject(
                        "CAPABILITY_UNAVAILABLE",
                        "Install or explicitly choose a provider.",
                        capability=cap,
                        candidates=candidates,
                    )
                providers[cap] = selected
                visit(selected, stack + [name])
            order.append(name)

        visit(key, [])
        planned = set(order) | {i for i, r in self.records.items() if r["enabled"]}
        for name in planned:
            m = self.records[name]["manifest"]
            for other in planned - {name}:
                if set(m.get("conflicts", [])) & {
                    other,
                    *self.records[other]["manifest"]["provides"],
                }:
                    reject("RESOURCE_BUSY", "Declared conflict.", holder=other, id=name)
        return {
            "approval": hashlib.sha256(
                json.dumps(
                    [
                        key,
                        providers,
                        [
                            (i, self.records[i]["source"], self.records[i]["digest"])
                            for i in order
                        ],
                    ],
                    sort_keys=True,
                ).encode()
            ).hexdigest(),
            "order": order,
            "providers": providers,
            "packages": [self.summary(i) for i in order],
        }

    def summary(self, key):
        r = self.records[key]
        m = r["manifest"]
        return {
            **{
                k: m.get(k, [])
                for k in (
                    "id",
                    "title",
                    "version",
                    "provides",
                    "requires",
                    "optional",
                    "effects",
                    "resources",
                    "entrypoints",
                    "external",
                )
            },
            "discovery": m.get("discovery", {}),
            "rollback_digest": r.get("previous", {}).get("digest"),
            "enabled": r["enabled"],
            "trusted": r.get("trusted") == r["digest"],
            "digest": r["digest"],
            "linked": r["linked"],
            "source": r["source"],
            "state": r.get("state", "disabled"),
            "owners": [h for h in self.hosts if h.startswith(key + "/")],
            "dependents": [
                i
                for i, v in self.records.items()
                if v["enabled"] and key in v.get("dependencies", [])
            ],
        }

    def verify(self, key):
        r = self.records[key]
        path = self.root / "snapshots" / r["digest"]
        if r["linked"] and read_tree(Path(r["source"]))[0]["digest"] != r["digest"]:
            reject(
                "TRUST_REQUIRED",
                "Development link changed. Disable and link again.",
                id=key,
            )
        actual, blob = read_tree(path)
        if actual["digest"] != r["digest"] or r["manifest"] != actual["manifest"]:
            reject("TRUST_REQUIRED", "Snapshot changed. Re-import this package.")
        return path, blob

    def module(self, key):
        r = self.records.get(key)
        if not r or not r["enabled"] or r.get("trusted") != r["digest"]:
            reject("TRUST_REQUIRED", "Plan and enable this exact Addon first.", id=key)
        path, blob = self.verify(key)
        if r.get("state") == "restart_required":
            reject("WRITE_REVOKED", "Restart required before reusing a resident Addon.")
        if key in self.modules:
            return self.modules[key]
        entries = r["manifest"].get("entrypoints", [])
        if not entries:
            reject("CAPABILITY_UNAVAILABLE", "This is a content-only package.")
        entry = entries[0]
        name = "_addon_" + r["digest"]
        mod = types.ModuleType(name)
        mod.__file__ = str(path / entry["file"])
        sys.modules[name] = mod
        try:
            exec(compile(blob[entry["file"]], mod.__file__, "exec"), mod.__dict__)
            if entry["kind"] == "runtime":
                if (
                    getattr(mod, "PLUGIN_API_VERSION", None) != 1
                    or getattr(mod, "PLUGIN_NAME", None) != key
                    or not callable(getattr(mod, "invoke", None))
                ):
                    reject("ADDON_INCOMPATIBLE", "Invalid runtime plugin contract.")
            elif not all(
                callable(getattr(mod, f, None))
                for f in ("probe", "bind", "heartbeat", "deliver", "unbind")
            ):
                reject("ADDON_INCOMPATIBLE", "Bridge contract incomplete.")
        except BaseException:
            sys.modules.pop(name, None)
            raise
        self.modules[key] = mod
        if getattr(mod, "PLUGIN_RUNTIME", None) == "resident":
            try:
                host = self.host(key, "default")
                if hasattr(mod, "start"):
                    host.state = mod.start(host)
            except BaseException:
                self.cleanup(key + "/default")
                self.modules.pop(key, None)
                sys.modules.pop(name, None)
                raise
        return mod

    def host(self, key, instance):
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,30}", instance):
            reject("INVALID_ARGUMENT", "Invalid instance name.")
        owner = key + "/" + instance
        current = self.hosts.get(owner)
        if current and not current.revoked.is_set():
            return current
        if current:
            reject(
                "WRITE_REVOKED",
                "Clean the revoked instance explicitly before reuse.",
                holder=owner,
            )
        if len(self.hosts) >= 128:
            reject("RESOURCE_BUSY", "Instance limit reached.")
        host = Host(self, key, instance)
        self.hosts[owner] = host
        return host

    def enable(self, key, a):
        plan = self.plan(key, a.get("providers"))
        if "approval" in a and a["approval"] != plan["approval"]:
            reject("TRUST_REQUIRED", "Plan has changed. Review the new plan.")
        new = []
        for i in plan["order"]:
            r = self.records[i]
            self.verify(i)
            if (
                r.get("trusted") != r["digest"]
                and a.get("approval") != plan["approval"]
                and (
                    a.get("trust")
                    if i == key
                    else a.get("trust_dependencies", {}).get(i)
                )
                != r["digest"]
            ):
                reject(
                    "TRUST_REQUIRED",
                    "Review plan and supply exact trust digest.",
                    id=i,
                    digest=r["digest"],
                )
        try:
            for i in plan["order"]:
                r = self.records[i]
                if r["enabled"]:
                    continue
                if r.get("state") != "disabled" or self.summary(i)["owners"]:
                    reject(
                        "RESOURCE_BUSY",
                        "Finish cleanup before enabling.",
                        id=i,
                        state=r.get("state"),
                    )
                new.append(i)
                r.update(
                    enabled=True,
                    trusted=r["digest"],
                    state="enabled",
                    dependencies=[
                        plan["providers"][c]
                        for c in r["manifest"].get("requires", [])
                        if plan["providers"][c] != "core"
                    ],
                )
                if r["manifest"].get("entrypoints"):
                    self.module(i)
            self.save()
        except BaseException:
            for i in reversed(new):
                self.disable(i)
                self.records[i].pop("trusted", None)
            self.save()
            raise
        return {"activated": new, "package": self.summary(key)}

    def cleanup(self, owner, guard=None):
        host = self.hosts[owner]
        host.revoked.set()
        rt = self.runtime
        rt.connected.revoke(owner)
        rt.background.signal_plugin(owner)
        rt.background.join_plugin(owner, 1)
        mod = self.modules.get(host.key)
        state = "disabled"
        try:
            if (
                host.processes
                or host.running
                or any(t["alive"] for t in rt.background.status(owner).values())
            ):
                state = "restart_required"
            else:
                cleaner = Host(self, host.key, host.instance)
                cleaner.state, cleaner.menu = host.state, host.menu
                if guard and host.initial_epoch == host.epoch:
                    cleaner.guard = cleaner.invocation(guard)
                if host.menu and (not cleaner.guard or rt.control.mode != "active"):
                    self.residuals[owner] = "cleanup_required"
                    return "cleanup_required"
                hook = getattr(mod, "cleanup", None) or getattr(mod, "stop", None)
                if hook:
                    hook(cleaner)
                if cleaner.menu:
                    cleaner.call("f10", "remove", {"item_id": "root"})
                if any(
                    x.get("teardown") == "reload"
                    for x in self.records[host.key]["manifest"].get("resources", [])
                ):
                    state = "mission_reload_required"
        except Exception as exc:
            state = "cleanup_failed"
            self.residuals[owner] = type(exc).__name__
        if state == "disabled":
            self.residuals.pop(owner, None)
            self.hosts.pop(owner, None)
            self.release(owner)
        else:
            self.residuals[owner] = state
        return state

    def disable(self, key, guard=None):
        r = self.records[key]
        deps = self.summary(key)["dependents"]
        if deps:
            reject("RESOURCE_BUSY", "Disable dependent packages first.", holders=deps)
        r["enabled"] = False
        self.runtime.connected.revoke(key)
        states = {
            o: self.cleanup(o, guard)
            for o in list(self.hosts)
            if o.startswith(key + "/")
        }
        r["state"] = next((v for v in states.values() if v != "disabled"), "disabled")
        if r["state"] == "disabled":
            mod = self.modules.pop(key, None)
            if mod:
                sys.modules.pop(mod.__name__, None)
        self.save()
        return {"state": r["state"], "instances": states}

    def close(self):
        for key in reversed(list(self.modules)):
            for owner in list(self.hosts):
                if owner.startswith(key + "/"):
                    self.cleanup(owner)

    def invoke(self, c, a):
        if c == "run":
            with self.lock:
                key = a["id"]
                mod = self.module(key)
                if self.records[key]["manifest"]["entrypoints"][0]["kind"] != "runtime":
                    reject("INVALID_ARGUMENT", "Use agent probe for a bridge.")
                host = self.host(key, a.get("instance", "default"))
                if host.running:
                    reject("RESOURCE_BUSY", "Instance is busy.", holder=host.owner)
                if host.managed and self.runtime.control.mode in (
                    "takeover",
                    "stopped",
                ):
                    reject(
                        "WRITE_REVOKED",
                        "Attach and explicitly authorize a new instance.",
                    )
                prior = host._invocation.set(host.invocation(a.get("guard", {})))
                host.running = True
            try:
                return mod.invoke(host, a["command"], dict(a.get("args", {})))
            finally:
                host._invocation.reset(prior)
                host.running = False
        with self.lock:
            return self.manage(c, a)

    def manage(self, c, a):
        key = a.get("id")
        if c == "list":
            return {
                "addons": [self.summary(i) for i in self.records],
                "leases": {k: sorted(v) for k, v in self.leases.items()},
                "residuals": self.residuals,
            }
        if c == "source":
            from .sources import source

            return source(self.runtime.repository_root, details=True)[1]
        if c == "read":
            from .discovery import guide

            return guide(self.runtime, a)
        if c == "init":
            m = {
                "schema": 1,
                "id": key,
                "title": a.get("title", key),
                "version": "1.0.0",
                "core_api": ">=2,<3",
                "provides": [key],
                "examples": ["README.md"],
            }
            kind = a.get("kind", "content")
            if kind not in ("content", "runtime"):
                reject("INVALID_ARGUMENT", "Choose content or runtime.")
            if kind == "runtime":
                m.update(
                    files=["plugin.py"],
                    effects=[],
                    entrypoints=[{"kind": "runtime", "api": 1, "file": "plugin.py"}],
                    discovery={
                        "keywords": [key],
                        "operations": {"echo": ["text"]},
                        "exit": "Disable the package.",
                    },
                )
            validate(m)
            path = Path(a["path"])
            path.mkdir(parents=True, exist_ok=False)
            write_json(path / MANIFEST, m)
            if kind == "runtime":
                (path / "plugin.py").write_text(
                    f"PLUGIN_NAME = {key!r}\nPLUGIN_API_VERSION = 1\n\n"
                    "def invoke(host, command, args):\n"
                    "    if command != 'echo':\n        host.fail('COMMAND_NOT_FOUND', 'Use echo.')\n"
                    "    return {'text': str(args.get('text', ''))[:256]}\n",
                    encoding="utf8",
                    newline="\n",
                )
            (path / "README.md").write_text(
                "# "
                + m["title"]
                + "\n\nDocument prerequisites, operation, failure and cleanup.\n",
                encoding="utf8",
            )
            return m
        if c == "pack":
            return pack(Path(a["path"]), Path(a["output"]))
        if c in {"link", "import", "inspect"}:
            if "path" not in a and c != "link":
                from .discovery import official

                source, record, blob = official(self.runtime, a)
            else:
                source = Path(a["path"]).resolve(strict=True)
                if c == "link" and not source.is_dir():
                    reject("INVALID_ARGUMENT", "Link a local directory.")
                record, blob = read_tree(source)
            if (
                key
                and key != record["manifest"]["id"]
                or a.get("digest", record["digest"]) != record["digest"]
            ):
                reject("TRUST_REQUIRED", "Check requested source identity.")
            if c == "inspect":
                return record
            key = record["manifest"]["id"]
            old = self.records.get(key)
            if old and (
                old["enabled"]
                or old.get("state", "disabled") != "disabled"
                or self.summary(key)["owners"]
                or not a.get("replace")
            ):
                reject(
                    "RESOURCE_BUSY",
                    "Disable, clean and explicitly replace duplicate ID.",
                    id=key,
                )
            snapshot(self.root / "snapshots", record, blob)
            self.records[key] = {
                **record,
                "enabled": False,
                "state": "disabled",
                "source": str(source),
                "linked": c == "link",
            }
            if old:
                self.records[key]["previous"] = {
                    k: old[k] for k in ("manifest", "digest", "hashes", "source")
                }
            self.save()
            return self.summary(key)
        if key not in self.records:
            reject("CAPABILITY_UNAVAILABLE", "Package is not installed.", id=key)
        if (
            "expected_digest" in a
            and a["expected_digest"] != self.records[key]["digest"]
        ):
            reject(
                "TRUST_REQUIRED",
                "The selected package has changed. Review its current plan.",
            )
        if c == "rollback":
            current = self.records[key]
            prev = current.get("previous")
            if current["enabled"] or self.summary(key)["owners"] or not prev:
                reject(
                    "RESOURCE_BUSY",
                    "Disable and clean first. A previous snapshot is required.",
                )
            if (
                a.get("digest") != prev["digest"]
                or read_tree(self.root / "snapshots" / prev["digest"])[0]["digest"]
                != prev["digest"]
            ):
                reject("TRUST_REQUIRED", "Review the previous digest and snapshot.")
            self.records[key] = dict(
                prev, linked=False, state="disabled", enabled=False
            )
            self.save()
            return self.summary(key)
        if c == "plan":
            return self.plan(key, a.get("providers"))
        if c == "enable":
            return self.enable(key, a)
        if c == "disable":
            return self.disable(key, a.get("guard"))
        if c == "cleanup":
            state = self.cleanup(
                key + "/" + a.get("instance", "default"), a.get("guard")
            )
            if (
                state == "disabled"
                and not self.records[key]["enabled"]
                and not self.summary(key)["owners"]
            ):
                self.records[key]["state"] = "disabled"
                mod = self.modules.pop(key, None)
                if mod:
                    sys.modules.pop(mod.__name__, None)
                self.save()
            return {"state": state}
        if c == "remove":
            if self.records[key]["enabled"] or self.summary(key)["owners"]:
                reject("RESOURCE_BUSY", "Disable and clean this package first.")
            del self.records[key]
            self.save()
            return {"removed": key, "source_preserved": True}
        reject("COMMAND_NOT_FOUND", "Unknown Addon command.")

    def examples(self, c, a):
        items = []
        for key, r in self.records.items():
            if not r["enabled"]:
                continue
            m = r["manifest"]
            for field in ("skills", "examples"):
                for path in m.get(field, []):
                    if (
                        a.get("query", "").casefold()
                        not in (key + " " + m["title"] + " " + path).casefold()
                    ):
                        continue
                    item = {
                        "id": key,
                        "version": m["version"],
                        "title": m["title"],
                        "kind": field,
                        "path": path,
                        "requires": m.get("requires", []),
                    }
                    if c == "show" and a["id"] == key and a["path"] == path:
                        return {
                            **item,
                            "text": self.verify(key)[1][path][:65536].decode(
                                "utf8", "replace"
                            ),
                        }
                    items.append(item)
        if c != "list":
            reject("INVALID_ARGUMENT", "Choose an indexed example or skill.")
        return {"items": items[:200]}


class Host:
    fail = staticmethod(reject)

    def __init__(self, registry, key, instance):
        self.registry = registry
        self.runtime = registry.runtime
        self.key = key
        self.instance = instance
        self.owner = key + "/" + instance
        self.root = registry.root / "snapshots" / registry.records[key]["digest"]
        self.workspace = (
            self.runtime.context.runtime_root / "workspace" / key / instance
        )
        if not self.workspace.resolve().is_relative_to(
            self.runtime.context.runtime_root.resolve()
        ):
            reject("INVALID_ARGUMENT", "Workspace link escapes runtime.")
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.revoked = threading.Event()
        self.menu = None
        self._invocation = ContextVar("invocation", default=None)
        effects = registry.records[key]["manifest"].get("effects", [])
        self.managed = bool(
            set(effects)
            & {
                "mission.write",
                "radio.write",
                "f10.write",
                "process.restart",
                "profile.write",
            }
            or getattr(registry.modules.get(key), "PLUGIN_RUNTIME", None) == "resident"
        )
        self.initial_epoch = self.epoch
        self.running = False
        self.state = None
        self.processes = set()

    def invocation(self, original):
        guard = dict(original)
        deadline = time.monotonic() + min(300, float(guard.get("ttl_ms", 30000)) / 1000)
        if "expires_at" in guard:
            deadline = min(
                deadline, time.monotonic() + float(guard["expires_at"]) - time.time()
            )
        guard["deadline"] = min(deadline, guard.get("deadline", deadline))
        guard["_generation"] = guard.get("generation", self.generation)
        guard["_sequence"] = 0
        return guard

    @property
    def guard(self):
        value = self._invocation.get()
        return value if value is not None else {}

    @guard.setter
    def guard(self, value):
        self._invocation.set(value)

    @property
    def paused(self):
        return self.runtime.control.mode == "paused"

    @property
    def generation(self):
        return self.runtime.control.generation

    @property
    def input_boundary(self):
        return self.runtime.control.input_boundary

    def require_active(self):
        guard = self.guard
        if (
            self.revoked.is_set()
            or not guard.get("operation_id")
            or not guard.get("parent_valid", lambda: True)()
        ):
            reject("WRITE_REVOKED", "Supply a fresh guard for this operation.")
        self.runtime.control.check(guard)

    @property
    def epoch(self):
        return self.runtime.control.epoch

    @property
    def muted(self):
        return self.runtime.control.muted or self.revoked.is_set()

    def start_background(self, name, target):
        with self.runtime.control.lock:
            if (
                self.revoked.is_set()
                or self.managed
                and self.runtime.control.mode in ("paused", "takeover", "stopped")
            ):
                reject("WRITE_REVOKED", "Worker start revoked.")
            context = copy_context()
            return self.runtime.background.start(
                self.owner, name, lambda stop: context.run(target, stop)
            )

    def reserve(self, name, shared=False):
        with self.registry.lock:
            if self.revoked.is_set():
                reject("WRITE_REVOKED", "Owner revoked.")
            holders = self.registry.leases.setdefault(name, set())
            if holders - {self.owner} and (
                not shared or name not in getattr(self.registry, "shared", set())
            ):
                reject("RESOURCE_BUSY", "Resource in use.", holders=sorted(holders))
            if not holders:
                if shared:
                    self.registry.shared.add(name)
                else:
                    self.registry.shared.discard(name)
            holders.add(self.owner)
        return {"holders": sorted(holders)}

    def call(self, plugin, command, args):
        if self.revoked.is_set():
            reject("WRITE_REVOKED", "Owner revoked.")
        if plugin not in {
            "lua",
            "grpc",
            "geo",
            "catalog",
            "mission",
            "debrief",
            "events",
            "telemetry",
            "logs",
            "session",
            "subscriptions",
            "f10",
            "addons",
        } or (plugin == "addons" and command != "run"):
            reject("WRITE_REVOKED", "Not a public SDK operation.")
        a = dict(args)
        if plugin == "subscriptions":
            self.managed = True
            a["owner"] = self.owner
            if command == "emit":
                a.setdefault(
                    "control_generation", self.guard.get("_generation", self.generation)
                )
        if plugin == "addons":
            parent = self.guard.get("parent_valid", lambda: True)
            a["guard"] = {
                **self.guard,
                "parent_valid": lambda: not self.revoked.is_set() and parent(),
            }
        prefix = self.owner.replace("/", ":") + ":"
        fields = (
            "item_id",
            "choice_id",
            "interaction_id",
            "action",
            "command_id",
            "parent_id",
        )
        if plugin == "f10":
            if command == "status":
                data = self._dispatch(plugin, command, a)
                return {
                    "session_id": data.get("session_id"),
                    "registrations": [
                        r
                        for r in data["registrations"]
                        if r["item_id"].startswith(prefix)
                    ],
                }
            if command == "clear":
                reject("WRITE_REVOKED", "Remove only your own subtree.")
            if command == "init" and not self.menu:
                root = self._dispatch(
                    "f10",
                    "init",
                    {**a, "player_ping": False, "root_name": "DCS-Harness"},
                )
                self.menu = self._dispatch(
                    "f10",
                    "add-menu",
                    {
                        "item_id": prefix + "root",
                        "parent_id": root["registration"]["item_id"],
                        "name": self.owner,
                    },
                )
            if command == "init":
                data = json.loads(json.dumps(self.menu))
            else:
                for k in fields:
                    if k in a:
                        a[k] = prefix + a[k]
                if command == "recent":
                    a["interaction_prefix"] = prefix
                if command == "ack":
                    known = self.call("f10", "recent", {"limit": 100})["inputs"]
                    if not set(a["input_ids"]) <= {i["input_id"] for i in known}:
                        reject(
                            "WRITE_REVOKED",
                            "Input belongs to another owner or is stale.",
                        )
                data = self._dispatch(plugin, command, a)
                if command == "remove" and args["item_id"] == "root":
                    self.menu = None
                if command == "recent":
                    data["inputs"] = [
                        i
                        for i in data["inputs"]
                        if i["interaction_id"].startswith(prefix)
                    ]
                    data["count"] = len(data["inputs"])
            for item in [data.get("registration", {}), *data.get("inputs", [])]:
                for k in fields:
                    if isinstance(item.get(k), str):
                        item[k] = item[k].removeprefix(prefix)
            return data
        return self._dispatch(plugin, command, a)

    def _dispatch(self, plugin, command, a):
        if online_write(plugin, command, a):
            self.managed = True
            guard = self.guard
            guard["_sequence"] = guard.get("_sequence", 0) + 1
            base = guard.get("operation_id")
            if not base:
                reject("WRITE_REVOKED", "Supply a current guard with an operation ID.")
            a["guard"] = {
                **self.guard,
                "owner": self.owner,
                "valid": lambda: (
                    not self.revoked.is_set()
                    and guard.get("parent_valid", lambda: True)()
                ),
                "operation_id": hashlib.sha256(
                    f"{base}/{self.owner}/{guard['_sequence']}".encode()
                ).hexdigest(),
            }
        result = self.runtime.dispatch(plugin, command, a)
        if not result.ok:
            reject(
                result.error.code, result.error.message, **(result.error.details or {})
            )
        return result.data

    def run(self, argv, cwd, timeout=30, env=None, *, managed=False):
        if (
            not isinstance(argv, (list, tuple))
            or not argv
            or not Path(argv[0]).is_absolute()
            or not Path(cwd).is_absolute()
            or not Path(cwd).resolve().is_relative_to(self.workspace.resolve())
        ):
            reject("INVALID_ARGUMENT", "Use absolute executable and working directory.")
        base = {
            k: v
            for k, v in os.environ.items()
            if k.upper()
            in {
                "PATH",
                "SYSTEMROOT",
                "WINDIR",
                "TEMP",
                "TMP",
                "LANG",
                "LC_ALL",
                "USERPROFILE",
                "LOCALAPPDATA",
                "APPDATA",
                "HOME",
            }
        }
        if managed:
            self.managed = True
            self.require_active()
        with (
            self.registry.process_slots,
            tempfile.TemporaryFile() as out,
            tempfile.TemporaryFile() as err,
        ):
            if self.revoked.is_set():
                reject("WRITE_REVOKED", "Process revoked before spawn.")
            if managed:
                self.runtime.control.preflight(self.guard)
                self.require_active()
            try:
                child = subprocess.Popen(
                    argv,
                    cwd=cwd,
                    stdin=subprocess.DEVNULL,
                    stdout=out,
                    stderr=err,
                    env={**base, **(env or {})},
                    shell=False,
                )
            except OSError:
                reject(
                    "CAPABILITY_UNAVAILABLE", "Check configured external executable."
                )
            self.processes.add(child)
            deadline = time.monotonic() + min(180, timeout)
            try:
                while child.poll() is None:
                    if (
                        self.revoked.wait(0.05)
                        or time.monotonic() > deadline
                        or max(os.fstat(f.fileno()).st_size for f in (out, err))
                        > 4 << 20
                    ):
                        child.kill()
                        child.wait(timeout=2)
                        reject(
                            "EFFECT_UNKNOWN",
                            "Process interrupted. Check output before retry.",
                            retry_safe=False,
                            sent=True,
                        )

                def read(f):
                    f.seek(0)
                    data = f.read((4 << 20) + 1)
                    if len(data) > 4 << 20:
                        reject(
                            "EFFECT_UNKNOWN",
                            "External output exceeded bound.",
                            retry_safe=False,
                        )
                    return data.decode("utf8", "replace")

                return {
                    "returncode": child.returncode,
                    "stdout": read(out),
                    "stderr": read(err),
                }
            finally:
                self.processes.discard(child)
