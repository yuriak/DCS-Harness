"""Joint-product contracts independent of official packages and user profiles."""

import json
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/src/py"))
from dcs_harness_runtime.packages import read_tree
from dcs_harness_runtime.resident import CapabilityRuntime
from dcs_harness_runtime.result import HarnessError
from dcs_harness_runtime.sources import source
from dcs_harness_runtime.watch import wait
from harness_sdk import Client


class Product(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.rt = CapabilityRuntime(self.root, mode="resident")
        self.addCleanup(self.rt.close)
        self.ctrl = self.rt.control
        self.ctrl.monitor = lambda stop: None
        self.ctrl.identify = lambda: "abc"
        self.ctrl.rpc = lambda service, method, **kwargs: {
            "GetMissionName": {"name": "External"},
            "GetTime": {"time": 12},
            "GetPaused": {"paused": False},
            "Get": {"unit": {"id": 22, "name": "Solo", "type": "Demo"}},
        }.get(method, {})
        self.criteria = {"units": ["Solo"]}
        self.run_ok("session", "attach", **self.criteria)

    def run_ok(self, f, c, **args):
        result = self.rt.dispatch(f, c, args)
        self.assertTrue(result.ok, result.error)
        return result.data

    def test_paired_content_approval_replace_rollback(self):
        pkg = self.root / "addons/local.weather"
        self.run_ok("addons", "init", id=pkg.name, path=str(pkg), title="改编云层")
        record = read_tree(pkg)[0]
        row = dict(record["manifest"], path=pkg.name, digest=record["digest"])
        (pkg.parent / "catalog.json").write_text(json.dumps({"packages": [row]}))
        with patch.dict("os.environ", {"DCS_HARNESS_ADDONS": ""}):
            found = self.run_ok("capabilities", "find", query="云层")
            self.assertFalse(found["matches"][0]["installed"])
            self.assertIn(
                "改编云层", self.run_ok("addons", "read", id=pkg.name)["text"]
            )
            self.assertEqual(self.run_ok("addons", "list")["addons"], [])
            self.run_ok("addons", "import", id=pkg.name)
            first = self.run_ok("addons", "plan", id=pkg.name)
            (pkg / "README.md").write_bytes(b"new")
            self.assertFalse(self.rt.dispatch("addons", "inspect", {"id": pkg.name}).ok)
            self.run_ok("addons", "import", path=str(pkg), replace=True)
            self.assertFalse(
                self.rt.dispatch(
                    "addons", "enable", {"id": pkg.name, "approval": first["approval"]}
                ).ok
            )
            previous = self.run_ok(
                "addons", "rollback", id=pkg.name, digest=record["digest"]
            )
            self.assertFalse(previous["trusted"])
            self.run_ok("addons", "enable", id=pkg.name, approval=first["approval"])
            self.run_ok("addons", "disable", id=pkg.name)
            self.run_ok("addons", "remove", id=pkg.name)
            self.assertEqual((pkg / "README.md").read_bytes(), b"new")
            self.assertFalse(source(self.root, self.root / "absent")[1]["available"])

    def test_portable_runtime_package(self):
        folder = self.root / "build"
        package = self.root / "portable.zip"
        key = "any.echo"
        self.run_ok("addons", "init", id=key, path=str(folder), kind="runtime")
        self.run_ok("addons", "pack", path=str(folder), output=str(package))
        with (
            tempfile.TemporaryDirectory() as dest,
            CapabilityRuntime(Path(dest), mode="resident") as other,
        ):

            def invoke(c, **a):
                res = other.dispatch("addons", c, a)
                self.assertTrue(res.ok, res.error)
                return res.data

            invoke("import", path=str(package))
            plan = invoke("plan", id=key)
            invoke("enable", id=key, approval=plan["approval"])
            self.assertEqual(
                invoke("run", id=key, command="echo", args={"text": "跨工作区"}),
                {"text": "跨工作区"},
            )
            invoke("disable", id=key)
            invoke("remove", id=key)
        self.assertTrue(package.exists())

    def test_bound_refresh_and_reload(self):
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "flight_fixture", ROOT / "tests/fixtures/transport.stub/bridge.py"
        )
        bridge = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bridge)
        scope = {"owner": "demo.fixture/one", "session_epoch": "abc"}
        with patch.object(self.rt.addons, "module", return_value=bridge):
            ticket = self.run_ok(
                "agent",
                "pair",
                **scope,
                workspace_id=self.ctrl.workspace_id,
                client_session="primary",
                provider="transport.stub",
                allow_fixed_notification=True,
                options={"pull": True},
            )
            auth = self.run_ok(
                "agent", "connect", ticket=ticket["ticket"], client_session="primary"
            )
            scope.update(binding_id=auth["binding_id"], generation=auth["generation"])
            self.run_ok("subscriptions", "add", source="emit", **scope)
            self.run_ok("subscriptions", "emit", **scope, action="alert", data={})
            claimed = self.run_ok("inbox", "claim", **scope)["deliveries"][0]
            self.run_ok("session", "refresh")
            self.run_ok("session", "attach")
            self.run_ok("inbox", "ack", **claimed, receipt="handled")
            self.ctrl.identify = lambda: "new"
            self.run_ok("session", "refresh")
            self.assertEqual(self.run_ok("agent", "status")["bindings"], [])
            self.assertFalse(self.rt.dispatch("agent", "heartbeat", auth).ok)

    def test_claim_refresh_ack(self):
        active = self.ctrl.command("resume", self.ctrl.snapshot())
        scope = {"owner": "local.weather/demo", "session_epoch": "abc"}
        self.run_ok("subscriptions", "add", **scope, source="emit")
        self.run_ok(
            "subscriptions",
            "emit",
            **scope,
            action="finished",
            data={"text": "untrusted"},
        )
        notice = self.run_ok(
            "watch", "wait", inbox={"owner": scope["owner"]}, timeout=0
        )
        self.assertEqual(notice["reason"], "pending_input")
        self.assertNotIn("untrusted", str(notice))
        claimed = self.run_ok("inbox", "claim", **scope)["deliveries"][0]
        for command, criteria in [
            ("refresh", {}),
            ("attach", {}),
            ("attach", self.criteria),
        ]:
            snap = self.run_ok("session", command, **criteria)
            self.assertEqual(snap["generation"], active["generation"])
            self.assertEqual(snap["mode"], "active")
        self.run_ok("inbox", "ack", **claimed, receipt="handled")
        g = Client.guard(active, unit="Solo", unit_id=21)
        with self.assertRaises(HarnessError):
            self.ctrl.write(
                "lua", "eval", {"guard": g}, lambda: self.fail("replaced unit")
            )
        g = Client.guard(active, unit="Solo", unit_id=22, ttl=0.001)
        time.sleep(0.005)
        with self.assertRaises(HarnessError):
            self.ctrl.write(
                "lua", "eval", {"guard": g}, lambda: self.fail("late dispatch")
            )

    def test_effect_readback_identity_and_delayed_flag(self):
        active = self.ctrl.command("resume", self.ctrl.snapshot())
        request = {
            "method": "SetUserFlag",
            "request": {"flag": "demo", "value": 3},
            "guard": Client.guard(active),
        }
        result = self.ctrl.write("grpc", "call", request, dict)
        op = result["operation_id"]
        value = 1
        original = self.ctrl.rpc
        self.ctrl.rpc = lambda s, m, **kw: (
            {"value": value} if m == "GetUserFlag" else original(s, m, **kw)
        )
        check = lambda: self.run_ok("control", "verify", operation_id=op)[
            "observation"
        ]["status"]
        self.assertEqual(check(), "different")
        value = 3
        self.assertEqual(check(), "observed")
        self.assertEqual(self.ctrl.operations[op]["effect"], "unverified")
        result = self.ctrl.write(
            "lua",
            "eval",
            {"guard": Client.guard(active, unit="Solo", unit_id=22)},
            dict,
        )
        op = result["operation_id"]
        self.ctrl.rpc = lambda s, m, **kw: {"unit": {"id": 99}}
        self.assertEqual(check(), "replaced")
        self.ctrl.command("takeover", {})
        with self.assertRaises(HarnessError):
            self.ctrl.verify_effect(op)

    def test_event_wake_and_cancellation(self):
        ledger = []
        started = threading.Event()

        def respond(p, c, args=None):
            if c == "boundary":
                data = {"session_id": "abc", "after_id": len(ledger)}
                started.set()
            else:
                data = {
                    "events": [
                        e
                        for e in ledger
                        if e["id"] > args["after_id"]
                        and e["event_type"] == args["event_type"]
                    ]
                }
            return SimpleNamespace(ok=True, data=data)

        request = {"events": {"event_type": "land"}, "timeout": 4}
        with patch.object(self.rt, "dispatch", respond), ThreadPoolExecutor() as pool:
            future = pool.submit(wait, self.rt, request, "first")
            self.assertTrue(started.wait(1))
            ledger.append({"session_id": "abc", "id": 1, "event_type": "other"})
            self.ctrl.signal()
            time.sleep(0.06)
            self.assertFalse(future.done())
            ledger.append({"session_id": "abc", "id": 2, "event_type": "land"})
            then = time.monotonic()
            self.ctrl.signal()
            result = future.result(1)
            print("watch matching event ms", round((time.monotonic() - then) * 1000, 2))
            self.assertEqual(result["reason"], "events")
            self.assertEqual(result["cursor"]["after_id"], 2)
            started.clear()
            future = pool.submit(
                wait, self.rt, dict(request, cursor=result["cursor"]), "next"
            )
            self.assertTrue(started.wait(1))
            self.ctrl.command("takeover", {})
            self.assertEqual(future.result(1)["reason"], "cancelled")
            with self.assertRaises(HarnessError):
                wait(self.rt, dict(request, cursor=result["cursor"]), "new")

    def test_sample_wake_hold_replay_gap(self):
        pages = {}

        def capture(n, h, instance="first"):
            pages[n] = {
                "snapshot": {
                    "session_id": "abc",
                    "snapshot_id": n,
                    "mission_time": n,
                    "captured_at": datetime.now(UTC).isoformat(),
                },
                "units": [
                    {
                        "unit": {"id": 1, "name": "Solo"},
                        "instance_id": instance,
                        "position": {"y_m": h},
                    }
                ],
                "truncated": False,
            }

        def respond(p, c, a):
            self.assertEqual(p, "telemetry")
            return SimpleNamespace(
                ok=True, data=pages[a.get("snapshot_id", max(pages))]
            )

        def poll(cursor=None, timeout=0):
            req = {
                "sample": {
                    "unit": "Solo",
                    "field": "altitude_m",
                    "threshold": 500,
                    "hold_s": 1,
                    "hysteresis": 5,
                },
                "timeout": timeout,
            }
            if cursor:
                req.update(cursor=cursor)
            return wait(self.rt, req, "sample")

        with patch.object(self.rt, "dispatch", respond), ThreadPoolExecutor() as pool:
            capture(1, 490)
            initial = poll()
            self.assertEqual(initial["reason"], "timeout")
            future = pool.submit(poll, initial["cursor"], 3)
            time.sleep(0.05)
            capture(2, 510)
            capture(3, 498)
            capture(4, 490)
            then = time.monotonic()
            wake = future.result(1)
            print("watch sample ms", round((time.monotonic() - then) * 1000, 2))
            self.assertEqual(wake["changes"][0]["reason"], "rise")
            self.assertEqual(wake["cursor"]["sample"]["snapshot"], 3)
            capture(5, 499, "reborn")
            second = poll(wake["cursor"])
            self.assertEqual(second["changes"][0]["reason"], "replaced")
            capture(40, 501)
            self.assertTrue(poll(second["cursor"])["gap"])

    def test_foreign_archive_precise_change(self):
        path = self.root / "源.miz"
        text = b'mission={ -- preserve\r\n weather={season={temperature=2}}, units={[1]={unitId=55,name="named"}},custom=true}'
        with zipfile.ZipFile(path, "x") as z:
            z.writestr("mission", text)
            z.writestr("payload.lua", b"unknown\0script")
        before = path.read_bytes()
        overview = self.run_ok("mission", "overview", path=str(path))
        changes = {
            "/mission/units/@unitId=55/name": "new name",
            "/mission/weather/season/temperature": 15,
        }
        args = {
            "path": str(path),
            "output": str(self.root / "copy.miz"),
            "parent_digest": overview["digest"],
            "changes": changes,
        }
        self.assertFalse(
            self.rt.dispatch("mission", "edit", dict(args, parent_digest="stale")).ok
        )
        self.run_ok("mission", "edit", **args)
        self.assertEqual(before, path.read_bytes())
        with zipfile.ZipFile(args["output"]) as archive:
            self.assertEqual(
                archive.read("mission"),
                text.replace(b"named", b"new name").replace(b"=2", b"=15"),
            )
            self.assertEqual(archive.read("payload.lua"), b"unknown\0script")
        response = self.rt.dispatch(
            "mission",
            "verify",
            {"base": str(path), "path": args["output"], "allow": [], "readback": False},
        )
        self.assertTrue(response.ok)
        self.assertEqual(response.to_dict()["outcome"]["status"], "fail")
        self.assertFalse(self.rt.dispatch("mission", "edit", args).ok)


if __name__ == "__main__":
    unittest.main()
