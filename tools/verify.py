"""Central acceptance entry. No game, real Agent, installation or live service."""

import argparse
import json
import os
import platform
import re
import subprocess
import sys
import time
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf8"))[
    "project"
]["version"]
SUITES = {
    "offline": (
        "A01–08 A10 A11 A14–17 A20",
        "Core fixtures and regression, telemetry twice",
    ),
    "adapters": (
        "A04–06 A09 A12 A13 A17 A18",
        "Independent SDK, simulated endpoints and Lua fixture",
    ),
    "interop": ("A19", "Explicitly configured external offline tools only"),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", choices=(*SUITES, "all-offline"), default="offline")
    parser.add_argument(
        "--addons",
        type=Path,
        help="Trusted independent Addons tree. Never discovered from an untrusted search path.",
    )
    parser.add_argument(
        "--config", type=Path, help="Opt into real offline tool execution for A19"
    )
    parser.add_argument("--candidate", default=VERSION)
    parser.add_argument("--output", type=Path, help="New evidence folder")
    parser.add_argument(
        "--list",
        action="store_true",
        help="List without running tests or creating output files",
    )
    parser.add_argument(
        "--exclude-client",
        choices=("claude", "codex", "dsh"),
        action="append",
        default=[],
    )
    args = parser.parse_args()
    sys.path.insert(0, str(ROOT / "tools/src/py"))
    from dcs_harness_runtime.sources import source

    tree, origin, _ = source(ROOT, args.addons, details=True)
    reviewed = bool(
        args.addons or origin.get("aligned") and origin["kind"] == "submodule"
    )
    os.environ.pop("DCS_REVIEWED_ADDONS", None)
    os.environ["DCS_EXCLUDED_PACKAGES"] = ",".join(
        "agent." + c for c in args.exclude_client
    )
    selected = list(SUITES) if args.suite == "all-offline" else [args.suite]
    if args.list:
        print(
            json.dumps({k: SUITES[k] for k in selected}, ensure_ascii=False, indent=2)
        )
        return 0
    out = (
        args.output or ROOT / "runtime/v2/verification" / str(time.time_ns())
    ).resolve()
    out.mkdir(parents=True, exist_ok=False)
    report = {
        "candidate": args.candidate,
        "origin": origin,
        "excluded_clients": args.exclude_client,
        "python": sys.version,
        "platform": platform.platform(),
        "started": time.time(),
        "results": [],
    }
    report["selected"] = selected
    report["pins"] = json.loads(
        (ROOT / "tools/upstream.json").read_text(encoding="utf8")
    )
    if "offline" in selected:
        report["static_version"] = VERSION

    def record(name, status, **extra):
        report["results"].append({"name": name, "status": status, **extra})
        (out / "manifest.json").write_text(
            json.dumps(report, indent=2), encoding="utf8"
        )

    def run(name, cmd, env=None):
        start = time.monotonic()
        if args.exclude_client and cmd[1:4] == ["-m", "unittest", "discover"]:
            cmd = [python, str(ROOT / "tools/selected_tests.py"), *cmd[4:]]
            for client in args.exclude_client:
                cmd += ["--exclude-client", client]
        path = out / (name + ".log")
        try:
            with path.open("xb") as log:
                code = subprocess.run(
                    cmd,
                    cwd=ROOT,
                    check=False,
                    env=env,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    timeout=1200,
                ).returncode
            status = "fail" if code else "pass"
            counts = {}
            if name == "A19":
                # argparse also exits with 2. Only an actual result file can establish missing prerequisites.
                try:
                    rows = json.loads(
                        (out / "A19/results.json").read_text(encoding="utf8")
                    )["results"]
                    states = [row["status"] for row in rows]
                    counts = {"cases": len(rows), "blocked": states.count("blocked")}
                    if (
                        code == 2
                        and "blocked" in states
                        and not set(states) - {"pass", "blocked"}
                    ):
                        status = "blocked"
                    if not rows or not code and set(states) != {"pass"}:
                        status = "fail"
                except (OSError, KeyError, TypeError, ValueError):
                    status = "fail"
            elif not name.startswith("catalog-"):
                log = path.read_text(encoding="utf8", errors="replace")
                found = re.search(r"^Ran (\d+) tests? in ", log, re.MULTILINE)
                skipped = re.search(r"skipped=(\d+)", log)
                counts = {
                    "cases": int(found[1]) if found else 0,
                    "skipped": int(skipped[1]) if skipped else 0,
                }
                if not counts["cases"]:
                    status = "fail"
                elif not code and skipped:
                    status = "blocked"
            record(
                name,
                status,
                exit=code,
                **counts,
                elapsed_ms=round(1000 * (time.monotonic() - start)),
                evidence=path.name,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            record(name, "fail", reason=type(exc).__name__, evidence=path.name)

    python = sys.executable
    if "offline" in selected:
        if not (ROOT / "runtime/v2/generated/grpc/dcs_grpc").is_dir():
            record(
                "A02 bindings",
                "blocked",
                reason="Prepare --profile development before running the complete regression.",
            )
        for catalog in ("aircraft", "geo"):
            run(
                "catalog-" + catalog,
                [
                    python,
                    str(ROOT / "tools" / ("build_" + catalog + "_catalog.py")),
                    "--check",
                ],
            )
        run("core", [python, "-m", "unittest", "discover", "-v", "-s", "tests"])
        run(
            "telemetry-repeat",
            [
                python,
                "-m",
                "unittest",
                "discover",
                "-v",
                "-s",
                "tests",
                "-p",
                "test_telemetry*.py",
            ],
        )
    if "adapters" in selected:
        if not reviewed or not (tree / "tests").is_dir():
            record("adapters", "blocked", reason="Specify --addons")
        else:
            run(
                "adapters",
                [python, "-m", "unittest", "discover", "-v", "-s", str(tree / "tests")],
            )
            run(
                "distribution",
                [
                    python,
                    "-m",
                    "unittest",
                    "discover",
                    "-v",
                    "-s",
                    "tests",
                    "-p",
                    "test_distribution.py",
                ],
                {**os.environ, "DCS_REVIEWED_ADDONS": str(tree)},
            )
            run(
                "connected-native",
                [
                    python,
                    "-m",
                    "unittest",
                    "discover",
                    "-v",
                    "-s",
                    "tests",
                    "-p",
                    "test_connected_native.py",
                ],
                {**os.environ, "DCS_REVIEWED_ADDONS": str(tree), "DCS_QA_TRACE": "1"},
            )
    if "interop" in selected:
        if (
            not reviewed
            or not args.config
            or not args.config.is_file()
            or not (tree / "tests/interop.py").is_file()
        ):
            record(
                "A19",
                "blocked",
                reason="Supply --addons and --config based on tests/interop.example.json.",
            )
        else:
            run(
                "A19",
                [
                    python,
                    str(tree / "tests/interop.py"),
                    "--core",
                    str(ROOT),
                    "--config",
                    str(args.config.resolve()),
                    "--output",
                    str(out / "A19"),
                ],
            )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    statuses = {r["status"] for r in report["results"]}
    return 1 if "fail" in statuses else 2 if "blocked" in statuses else 0


if __name__ == "__main__":
    raise SystemExit(main())
