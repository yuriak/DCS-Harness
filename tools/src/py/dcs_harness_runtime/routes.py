"""Public API 2 routes sharing the existing dispatcher and envelope."""

import importlib.util
import importlib.metadata
import sys
import zipfile
from .addons import BUILTINS
from . import discovery
from .control import online_write, reject

COMMANDS = {
    "doctor": "status probe paths",
    "capabilities": "list find",
    "describe": "show",
    "addons": "source read init inspect import rollback link list plan enable disable cleanup remove pack run",
    "examples": "list show",
    "mission": "inspect overview edit create diff verify accept record",
    "debrief": "summarize",
    "session": "attach status refresh",
    "resident": "shutdown info",
    "watch": "wait cancel",
    "control": "install status history evidence verify mute pause resume takeover stop",
    "subscriptions": "add list pause resume remove emit",
    "inbox": "list wait claim ack cancel",
    "agent": "probe pair connect heartbeat deliver receipt status disconnect",
    "ui": "start status stop",
}
STATIC = {
    "doctor": {"status", "paths"},
    "capabilities": {"list", "find"},
    "describe": {"show"},
    "addons": {"inspect", "list", "plan", "source", "read"},
    "plugins": {"list", "describe", "validate", "status"},
    "grpc": {"describe", "services"},
    "examples": {"list", "show"},
}


def direct(plugin, command):
    return (
        command in STATIC.get(plugin, ())
        or plugin in {"catalog", "mission", "debrief"}
        or (plugin == "geo" and command not in {"convert", "status"})
    )


def dependencies():
    modules = {}
    for name, dist in (
        ("dcs", "pydcs"),
        ("grpc", "grpcio"),
        ("yaml", "PyYAML"),
        ("lark", "lark"),
        ("jsonschema", "jsonschema"),
        ("packaging", "packaging"),
    ):
        spec = importlib.util.find_spec(name)
        try:
            version = importlib.metadata.version(dist)
        except importlib.metadata.PackageNotFoundError:
            version = None
        modules[name] = {
            "installed": bool(spec),
            "version": version,
            "origin": spec.origin if spec else None,
        }
    return modules


def doctor(rt, probe=False):
    modules = dependencies()
    ctx = rt.context
    live = (
        ctx.environment_ready
        and modules["grpc"]["installed"]
        and (ctx.generated_root / "grpc/dcs_grpc/dcs/dcs_pb2.py").is_file()
    )
    packages = rt.addons.invoke("list", {})
    _, info, _ = discovery.source(rt.repository_root)
    prepared = all(
        modules[name]["installed"]
        for name in ("yaml", "packaging", "jsonschema", "lark")
    )
    capabilities = []
    for cap, p in BUILTINS.items():
        needs_live = cap.startswith("live.") or p == "events"
        installed = (
            live
            if needs_live
            else modules["dcs"]["installed"]
            if cap == "mission.pydcs"
            else True
        )
        if p == "lua":
            installed = installed and ctx.environment.get("grpc", {}).get(
                "eval_enabled", False
            )
        capabilities.append(
            {
                "capability": cap,
                "provider": "core",
                "version": 2,
                "installed": bool(installed),
                "mode": "resident" if needs_live else "offline",
                "status": "unverified" if installed else "unavailable",
                "effects": ["controlled writes"]
                if p in ("lua", "grpc", "f10", "mission")
                else ["read"],
                "evidence": {"source": "local install", "live_checked": False},
                "blocked_by": None
                if installed
                else ("live setup or Eval" if needs_live else "author profile"),
                "next": (
                    "describe " + p
                    if installed
                    else "setup --profile " + ("live" if needs_live else "author")
                ),
            }
        )
    for row in packages["addons"]:
        for cap in row["provides"]:
            capabilities.append(
                {
                    "capability": cap,
                    "provider": row["id"],
                    "version": row["version"],
                    "status": row["state"],
                    "requires": row["requires"],
                    "effects": row["effects"],
                    "mode": "resident",
                    "external": "unverified" if row["external"] else "not_required",
                    "installed": True,
                    "trusted": row["trusted"],
                    "enabled": row["enabled"],
                    "dependencies": row["external"],
                    "evidence": {"digest": row["digest"], "source": "local manifest"},
                    "blocked_by": None if row["enabled"] else "activation",
                    "next": "addons run" if row["enabled"] else "addons plan",
                }
            )
    return {
        "api": 2,
        "python": sys.version,
        "executable": sys.executable,
        "dependencies": modules,
        "legacy_present": (rt.repository_root / "config/environment.yaml").exists()
        or (rt.repository_root / "runtime/venv").exists(),
        "capabilities": capabilities,
        "commands": COMMANDS,
        "addons": packages,
        "session": rt.control.observe(
            {**rt.control.criteria, "libraries": ["mist", "moose"]}
            if not rt.control.epoch
            else None
        )
        if probe
        else rt.control.snapshot(),
        "agent": rt.connected.snapshot(),
        "setup": ctx.environment_ready,
        "product": "2.1.0rc1",
        "collection": info,
        "offline_ready": prepared,
        "author_ready": modules["dcs"]["installed"] and prepared,
        "live_configured": live,
        "host_paths": ctx.environment.get("host_paths", {}),
        "next": "session attach"
        if live
        else "find mission"
        if prepared
        else "setup --profile offline",
    }


def route(rt, p, c, a, request_id, meta):
    if (
        rt.mode == "direct"
        and not direct(p, c)
        and (
            p in COMMANDS
            or p in {"events", "logs", "telemetry", "grpc", "lua", "f10", "geo"}
        )
    ):
        reject(
            "CAPABILITY_UNAVAILABLE",
            "This operation requires the resident. Use --backend auto.",
        )
    # Legacy resident plugins own their own operations. Only shutdown is reserved.
    builtin = p in COMMANDS and (p != "resident" or c in ("shutdown", "info"))
    if builtin and c not in COMMANDS[p].split():
        reject("COMMAND_NOT_FOUND", "Check the command list.", commands=COMMANDS[p])
    if builtin or p == "events" and c in {"wait", "cancel"}:
        meta.update(plugin_source="builtin", plugin_runtime=rt.mode, plugin_load="core")
        try:
            if p == "resident":
                if c == "info":
                    return dict(
                        product="2.1.0rc1",
                        workspace=str(rt.repository_root),
                        pid=discovery.os.getpid(),
                        session=rt.control.snapshot(),
                        activity=rt.addons.inventory(),
                    )
                if a.get("resident_instance_id") != rt.control.resident_instance_id:
                    reject("STALE_SESSION", "Confirm current resident_instance_id.")
                rt.control.command("stop", {})
                rt.stop_event.set()
                return {"stopping": True}
            if p == "doctor":
                if c == "paths":
                    return discovery.platform_report(rt)
                return doctor(rt, c == "probe")
            if p == "capabilities":
                if c == "find":
                    return discovery.discover(rt, a)
                return {"capabilities": doctor(rt)["capabilities"]}
            if p == "describe":
                name = a.get("name") or a["_"][0]
                return discovery.describe(
                    rt,
                    name,
                    a.get("operation") or next(iter(a.get("_", [])), None),
                    COMMANDS,
                )
            if p == "watch":
                from .watch import wait

                return (
                    wait(rt, a, request_id)
                    if c == "wait"
                    else rt.control.wait(c, a, request_id)
                )
            if p == "events":
                return rt.control.wait(c, a, request_id)
            if p == "control":
                return rt.control.command(c, a)
            if p == "session":
                return (
                    rt.control.observe(a, attach=True)
                    if c == "attach"
                    else rt.control.observe()
                    if c == "refresh"
                    else rt.control.snapshot()
                )
            if p == "addons":
                if c in ("read", "inspect", "import", "plan") and a.get("_"):
                    if "id" in a or len(a["_"]) != 1:
                        reject("INVALID_ARGUMENT", "Supply a single package id.")
                    a["id"] = a.pop("_")[0]
                return rt.addons.invoke(c, a)
            if p == "examples":
                return rt.addons.examples(c, a)
            if p == "ui":
                return rt.ui.command(c)
            if p in {"mission", "debrief"}:
                from . import artifacts

                return artifacts.invoke(rt, p, c, a)
            return rt.connected.invoke(p, c, a)
        except ImportError as exc:
            reject(
                "CAPABILITY_UNAVAILABLE",
                "Install the required profile.",
                module=exc.name,
            )
        except (
            ValueError,
            TypeError,
            KeyError,
            IndexError,
            AttributeError,
            OSError,
            RecursionError,
            zipfile.BadZipFile,
        ) as exc:
            reject(
                "INVALID_ARGUMENT",
                "Check the command, input paths and required fields.",
                cause=type(exc).__name__,
                field=str(exc)[:100] if isinstance(exc, KeyError) else None,
            )
    loaded, status = rt.prepare_plugin(p)
    meta.update(
        plugin_source=loaded.spec.source.value,
        plugin_runtime=loaded.runtime.value,
        plugin_load=status,
    )

    def invoke():
        return loaded.invoke(rt.context, c, a)

    if online_write(p, c, a):
        return rt.control.write(p, c, a, invoke)
    return invoke()
