"""Versioned handoff for immutable originals, fresh candidates and selective approval."""

from __future__ import annotations

import math
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import uuid
import zipfile
from pathlib import Path

from .aircraft_catalog import AircraftCatalogRegistry
from .miz_data import (
    MAX_BYTES,
    canonical,
    derived_theatre,
    differences,
    digest,
    open_archive,
    pointer,
    summary,
    walk,
)
from .result import ErrorCode, HarnessError

COUNTRIES = {"J-11A": "China", "Su-27": "Russia", "Su-25T": "Russia", "F-16C_50": "USA"}


def read(path):
    if not path.is_file():
        raise ValueError("A regular input file is required")
    with path.open("rb") as stream:
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("Input exceeds 128 MiB")
    return raw


def publish(path, raw):
    """Publish complete bytes without replacing a pre-existing or racing writer."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as folder:
        tmp = Path(folder) / "ready"
        tmp.write_bytes(raw)
        os.link(tmp, path)


def _objects(raw, contract=None, create=None):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "candidate.miz"
        if raw is not None:
            path.write_bytes(raw)
        try:
            proc = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    str(Path(__file__).with_name("pydcs_worker.py")),
                ],
                input=canonical({"create": create, "contract": contract}),
                capture_output=True,
                cwd=folder,
                env={
                    **{
                        k: v
                        for k, v in os.environ.items()
                        if k.upper()
                        in {
                            "PATH",
                            "SYSTEMROOT",
                            "WINDIR",
                            "HOME",
                            "USERPROFILE",
                            "LANG",
                            "LOCALAPPDATA",
                            "APPDATA",
                        }
                    },
                    "TMPDIR": folder,
                    "TEMP": folder,
                    "TMP": folder,
                },
                timeout=45,
            )
            if proc.returncode or len(proc.stdout) > 2_000_000:
                return {
                    "status": "fail",
                    "reason": "Worker failed or exceeded report budget",
                    "exit": proc.returncode,
                }, None
            answer = json.loads(proc.stdout)
            return answer, read(path) if create and path.is_file() else None
        except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
            return {"status": "unknown", "reason": type(exc).__name__}, None


def _create(runtime, args, path):
    if path.exists() or path.is_symlink():
        raise FileExistsError(path.name)
    aircraft = args.get("aircraft", "Su-27")
    country = args.get("country", COUNTRIES.get(aircraft))
    if not country:
        raise ValueError("Specify a pydcs country for this aircraft.")
    skill = args.get("skill", "Player")
    group_name = args.get("group", "TestFlight")
    terrain = args.get("terrain", "Caucasus")
    if (
        skill not in ("Player", "Client")
        or not isinstance(group_name, str)
        or not group_name.strip()
    ):
        raise ValueError("Select Player or Client and a group name.")
    if terrain != "Caucasus" and "start" not in args:
        raise ValueError("Specify start for this terrain.")
    start = args.get("start", dict(x=-280000, y=680000, alt=4000, speed=220))
    points = args.get("waypoints", [{**start, "x": start["x"] + 20000}])
    if not isinstance(points, list) or not 1 <= len(points) <= 64:
        raise ValueError("Specify 1–64 waypoints.")
    for point in (start, *points):
        if (
            set(point) != {"x", "y", "alt", "speed"}
            or not all(
                type(v) in (float, int) and math.isfinite(v) for v in point.values()
            )
            or point["speed"] <= 0
            or point["alt"] <= 0
        ):
            raise ValueError("Provide x, y, positive alt in metres and speed in m/s.")
    temperature = args.get("temperature", 20)
    if type(temperature) not in (float, int) or not -60 <= temperature <= 60:
        raise ValueError("Temperature outside supported range.")
    count = args.get("count", 1)
    if type(count) is not int or not 1 <= count <= 4:
        raise ValueError("count must be an integer from 1 through 4")
    catalog = AircraftCatalogRegistry(runtime.repository_root)
    pylons = args.get("pylons")
    if "stores" in args:
        if pylons is not None:
            raise ValueError("Choose stores or pylons")
        pylons = {}
        for row in args["stores"]:
            index = row["pylon"]
            query = row["query"]
            if str(index) in pylons or not isinstance(query, str) or not query.strip():
                raise ValueError("Duplicate pylon or missing store alias")
            found = catalog.stores(aircraft, pylon=index, query=query, limit=10)
            if found["matched_count"] != 1:
                raise HarnessError(
                    ErrorCode.INVALID_ARGUMENT,
                    "Store alias must match exactly one compatible store",
                    details=found,
                )
            pylons[str(index)] = found["stores"][0]["clsid"]
    if pylons is not None:
        checked = catalog.validate_loadout(aircraft, pylons)
        if not checked["valid"]:
            raise HarnessError(
                ErrorCode.INVALID_ARGUMENT,
                "Incompatible loadout",
                details={"validation": checked, "next": "catalog loadout-stores"},
            )
    scripts = ["first.lua", "second.lua"] if args.get("markers") else []
    spec = dict(
        country=country,
        aircraft=aircraft,
        count=count,
        pylons=pylons,
        scripts=scripts,
        skill=skill,
        group=group_name,
        start=start,
        waypoints=points,
        terrain=terrain,
        temperature=temperature,
    )
    group = dict(
        name=group_name,
        unit_types={aircraft: count},
        unit_count=count,
        route={"point_count": len(points) + 1},
    )
    if pylons is not None:
        group["payload"] = pylons
    contract = {"aircraft_groups": [group]}
    if scripts:
        contract["startup"] = {"resources": scripts}
    result, raw = _objects(None, contract, spec)
    if not raw or not result.get("contract", {}).get("ok"):
        raise HarnessError(
            ErrorCode.CAPABILITY_UNAVAILABLE,
            "pydcs generation or independent reload blocked",
            details=result,
        )
    archive = open_archive(raw)
    players = slots(archive)
    expected = dict(
        type=aircraft,
        skill=skill,
        **start,
    )
    if (
        len(players) != (count if skill == "Client" else 1)
        or any(
            not math.isclose(players[0].get(k), v, abs_tol=0.01)
            if isinstance(v, (int, float))
            else players[0].get(k) != v
            for k, v in expected.items()
        )
        or archive["missing"]
        or archive["opaque"]
        or startup_comparison(archive, contract)
    ):
        raise HarnessError(
            ErrorCode.INVALID_ARGUMENT,
            "Raw player or archive contract failed",
            details={"players": players, "opaque": archive["opaque"]},
        )
    publish(path, raw)
    return contract, result, digest(raw)


def slots(archive):
    out = []
    coalition = archive["tables"].get("mission", {}).get("coalition", {})
    for parts, v in walk(coalition, ()):
        if (
            isinstance(v, dict)
            and len(parts) >= 3
            and parts[-2] == "units"
            and v.get("skill") in ("Player", "Client")
        ):
            out.append(
                {
                    "side": parts[0],
                    **{
                        k: v.get(k)
                        for k in (
                            "unitId",
                            "name",
                            "type",
                            "skill",
                            "x",
                            "y",
                            "alt",
                            "speed",
                        )
                    },
                }
            )
    return out


def startup_comparison(archive, contract):
    """Check the compiled action list independently of the editor's trigger table."""
    if not contract or not contract.get("startup"):
        return []
    expected = contract["startup"]
    mission = archive["tables"].get("mission", {})
    resources = archive["tables"].get("l10n/DEFAULT/mapResource", {})
    rules = mission.get("trigrules", {})
    indices = [
        i
        for i in sorted(rules, key=lambda n: int(n))
        if rules[i].get("predicate") == "triggerStart"
    ]
    index = expected.get("trigger_index", 0)
    if type(index) is not int or not 0 <= index < len(indices):
        return [{"code": "MISSION_START_TRIGGER_NOT_FOUND"}]
    slot = indices[index]
    text = mission.get("trig", {}).get("actions", {}).get(slot, "")
    keys = re.findall(
        r'a_do_script_file\s*\(\s*getValueResourceByKey\s*\(\s*"([^"]+)"\s*\)\s*\)',
        text,
    )
    actual = [resources.get(k) for k in keys]
    if actual != expected.get("resources", []):
        return [
            {
                "code": "COMPILED_STARTUP_ORDER_MISMATCH",
                "trigger": slot,
                "actual": actual,
                "expected": expected.get("resources", []),
            }
        ]
    return []


def verify(runtime, command, args):
    policies = args.get("derived_members", [])
    if "derived_members" in args and (
        command not in ("verify", "record")
        or policies not in ([], ["theatre"])
        or (policies and not args.get("base"))
    ):
        raise ValueError(
            "Use derived_members [] or ['theatre'] on verify/record with a base"
        )
    path = Path(args["output"] if command == "create" else args["path"]).absolute()
    if args.get("base") and Path(args["base"]).suffix.lower() != ".miz":
        raise ValueError("A .miz base path is required")
    if path.suffix.lower() != ".miz":
        raise ValueError("A .miz path is required")
    if command == "create":
        extra = set(args) - {
            "output",
            "aircraft",
            "country",
            "start",
            "waypoints",
            "skill",
            "group",
            "terrain",
            "temperature",
            "markers",
            "count",
            "stores",
            "pylons",
        }
        if extra:
            raise ValueError("Unsupported create options: " + ", ".join(sorted(extra)))
    contract = args.get("contract")
    objects = None
    generated = None
    if command == "create":
        contract, objects, generated = _create(runtime, args, path)
    raw = read(path)
    sha = digest(raw)
    if generated and sha != generated:
        raise ValueError("Candidate replaced during publication")
    if args.get("output_digest", sha) != sha:
        raise ValueError("Stale output digest")
    archive = open_archive(raw)
    base = args.get("base")
    differences_list = []
    parent_sha = None
    parent = None
    if base:
        parent = Path(base)
        parent_raw = read(parent)
        parent_sha = digest(parent_raw)
        if args.get("parent_digest", parent_sha) != parent_sha:
            raise ValueError("Stale source digest")
        previous = open_archive(parent_raw)
        differences_list = differences(previous, archive)
    elif command in ("diff", "accept"):
        raise ValueError("base is required")
    if objects is None:
        objects = {"status": "skipped"}
        if (
            not archive["opaque"]
            and "mission" in archive["tables"]
            and args.get("readback", True)
        ):
            objects, _ = _objects(raw, contract)
    expect = args.get("expect", {})
    allow = args.get("allow", [])
    if (
        not isinstance(expect, dict)
        or not isinstance(allow, list)
        or not all(isinstance(k, str) for k in allow)
    ):
        raise ValueError(
            "Use exact pointer arrays for allow and pointer/value objects for expect"
        )
    pending = set(expect)
    violations = startup_comparison(archive, contract)
    derived = []
    if "theatre" in policies:
        derived, errors = derived_theatre(
            previous, archive, differences_list, parent_sha, sha
        )
        violations.extend(errors)
    for name, table in archive["tables"].items():
        for parts, value in walk(table, (name,)):
            if not pending:
                break
            key = pointer(parts)
            if key in pending:
                pending.remove(key)
                if value != expect[key] or isinstance(value, bool) != isinstance(
                    expect[key], bool
                ):
                    violations.append(
                        {"path": key, "expected": expect[key], "actual": summary(value)}
                    )
    violations.extend({"path": key, "missing": True} for key in sorted(pending))
    waivers = []
    if args.get("history"):
        history = json.loads(read(Path(args["history"])))
        if history["output_digest"] != sha or history["parent_digest"] != parent_sha:
            raise ValueError("Approval is bound to a different pair of digests")
        for waiver in history["waivers"]:
            if waiver["change"] not in differences_list or not waiver["reason"].strip():
                raise ValueError("Stale waiver")
            waivers.append(waiver)
    if command == "accept":
        if args.get("parent_digest") != parent_sha or args.get("output_digest") != sha:
            raise ValueError(
                "Review the diff and supply both digests before approving one field"
            )
        row = next(
            (d for d in differences_list if d["change_id"] == args["change_id"]), None
        )
        if not row or not args["reason"].strip() or row["identity"] == "ambiguous":
            raise ValueError("An unambiguous reviewed change and reason are required")
        waivers.append(
            {"change": row.copy(), "reason": args["reason"], "at": time.time()}
        )
    waived = {w["change"]["change_id"] for w in waivers}
    accounted = {d["change_id"] for d in derived}
    unexpected = [
        d["change_id"]
        for d in differences_list
        if d["path"] not in allow
        and d["category"] != "format"
        and d["change_id"] not in waived
        and d["change_id"] not in accounted
    ]
    specified = bool(expect or contract or "allow" in args or waivers or policies)
    status = "skipped"
    if specified:
        status = "fail" if unexpected or violations else "pass"
        if archive["opaque"] or (base and previous["opaque"]):
            status = "unknown" if status == "pass" else status
        if contract and not objects.get("contract", {}).get("ok") and status != "fail":
            status = "fail" if "contract" in objects else "unknown"
    checks = {
        "archive": "fail"
        if archive["missing"]
        else "unknown"
        if any(n.endswith("/mapResource") for n in archive["opaque"])
        else "pass",
        "lua": "unknown"
        if archive["opaque"] or "mission" not in archive["tables"]
        else "pass",
        "pydcs": objects["status"],
        "contract": status,
        "live": "skipped",
    }
    mission = archive["tables"].get("mission", {})
    blocked = [name for name, status in checks.items() if status == "fail"]
    uncertain = [
        name for name, status in checks.items() if status in ("unknown", "unavailable")
    ]
    report = dict(
        outcome=dict(
            status="fail"
            if blocked
            else "unknown"
            if uncertain
            else "pass"
            if status == "pass"
            else "inspected",
            failed=blocked,
            unknown=uncertain,
            live_verified=False,
        ),
        schema=1,
        artifact_id=uuid.uuid4().hex,
        created_at=time.time(),
        parent_digest=parent_sha,
        output_digest=sha,
        tool="pydcs" if generated else args.get("tool", "harness"),
        version=objects.get("version") if generated else args.get("version", "2.1"),
        changes_requested=allow,
        derived_members=policies,
        derived_changes=derived,
        invariants={"expect": expect, "contract": contract},
        differences=differences_list,
        unexpected=unexpected,
        waivers=waivers,
        violations=violations,
        checks=checks,
        objects=objects,
        evidence=args.get("evidence", []),
        members=archive["members"],
        missing=archive["missing"],
        opaque=archive["opaque"],
        warnings=archive["warnings"],
        mission_version=mission.get("version"),
        theatre=mission.get("theatre"),
        slots=slots(archive),
        contract_specified=specified,
    )
    if digest(read(path)) != sha or (parent and digest(read(parent)) != parent_sha):
        raise ValueError("Input changed during handoff")
    if command in ("accept", "record", "create"):
        sidecar = path.with_name(path.name + "." + report["artifact_id"] + ".json")
        report["sidecar"] = sidecar.name
        publish(sidecar, canonical(report))
    return report


def invoke(runtime, plugin, command, args):
    try:
        if plugin == "mission" and command in ("overview", "edit"):
            from .scenario import overview, edit

            return overview(runtime, args) if command == "overview" else edit(args)
        if plugin == "mission" and command in (
            "inspect",
            "create",
            "verify",
            "diff",
            "accept",
            "record",
        ):
            report = verify(runtime, command, args)
            runtime.artifact_summary = {
                k: report[k]
                for k in (
                    "artifact_id",
                    "parent_digest",
                    "output_digest",
                    "checks",
                    "created_at",
                )
            }
            runtime.artifact_summary.update(
                changes=[
                    {
                        "path": d["path"][:160],
                        "category": d["category"],
                        "unexpected": d["change_id"] in report["unexpected"],
                    }
                    for d in report["differences"][:20]
                ],
                total_changes=len(report["differences"]),
            )
            return report
        if plugin == "debrief" and command == "summarize":
            from .debrief import summarize

            return summarize(runtime, args)
        raise HarnessError(ErrorCode.COMMAND_NOT_FOUND, "Unknown artifact operation")
    except FileExistsError as exc:
        raise HarnessError(
            ErrorCode.RESOURCE_BUSY, "Output already exists. Choose a fresh name."
        ) from exc
    except (
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        OSError,
        RuntimeError,
        zipfile.BadZipFile,
    ) as exc:
        raise HarnessError(
            ErrorCode.INVALID_ARGUMENT,
            "Artifact operation rejected",
            details={"cause": type(exc).__name__, "reason": str(exc)[:256]},
        ) from exc
