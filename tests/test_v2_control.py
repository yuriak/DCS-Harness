"""A01/03/04/08/14/15/17/20. Temporary repositories and no simulator."""

import json
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/src/py"))

from dcs_harness_runtime.control import ticket
from dcs_harness_runtime.local_lock import acquire
from dcs_harness_runtime.resident import CapabilityRuntime
from dcs_harness_runtime.result import HarnessError, ResultEnvelope


class RuntimeCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.rt = CapabilityRuntime(self.root, mode="resident")
        self.addCleanup(self.rt.close)
        self.control = self.rt.control
        self.control.identify = lambda: "42"
        self.control.epoch = "42"
        self.control.monitor = lambda stop: None
        self.control.rpc = Mock(
            side_effect=lambda service, method, **kw: {
                "GetMissionName": {"name": "sample"},
                "GetTime": {"time": 0},
            }.get(method, {})
        )
        self.control.observe({}, attach=True)
        self.guard = {
            **self.control.command("resume", self.control.snapshot()),
            "operation_id": "op",
        }

    def make(self, name="demo.content", requires=None, code=None):
        path = self.root / name
        path.mkdir()
        m = {
            "schema": 1,
            "id": name,
            "title": "Example",
            "version": "1.0.0",
            "requires": requires or [],
            "provides": [name],
            "examples": ["guide.md"],
        }
        if code:
            m.update(
                entrypoints=[{"kind": "runtime", "api": 1, "file": "main.py"}],
                files=["main.py"],
            )
            (path / "main.py").write_text(code)
        (path / "guide.md").write_text("An example")
        (path / "addon.json").write_text(json.dumps(m))
        return path

    def addon(self, action, **a):
        return self.rt.addons.invoke(action, a)

    def test_legacy_workspace_stays_untouched(self):
        old = self.root / "config/environment.yaml"
        old.parent.mkdir()
        old.write_bytes(b"old: [")
        with CapabilityRuntime(self.root, mode="direct") as rt:
            self.assertTrue(rt.dispatch("doctor", "status").data["legacy_present"])
            self.assertFalse(rt.dispatch("lua", "eval", {"code": "return 1"}).ok)
        self.assertEqual(old.read_bytes(), b"old: [")

    def test_discovery_cannot_activate_and_digest_pins_link(self):
        marker = self.root / "executed"
        code = f"""from pathlib import Path
Path({str(marker)!r}).touch()
PLUGIN_NAME='demo.script'
PLUGIN_API_VERSION=1
def invoke(host,c,a):return host.owner
"""
        source = self.make("demo.script", code=code)
        digest = self.addon("link", path=source)["digest"]
        for _ in range(2):
            self.addon("list")
            self.addon("plan", id="demo.script")
            self.rt.dispatch("doctor", "status")
            self.rt.fast_status()
        with self.assertRaises(HarnessError):
            self.addon("enable", id="demo.script", trust="bad")
        self.assertFalse(marker.exists())
        self.addon("enable", id="demo.script", trust=digest)
        self.assertTrue(marker.exists())
        (source / "main.py").write_text("raise RuntimeError")
        with self.assertRaises(HarnessError):
            self.addon("run", id="demo.script", command="go")
        self.addon("disable", id="demo.script")
        self.addon("remove", id="demo.script")
        self.assertTrue(source.exists())

    def test_content_round_trip_and_malicious_archive(self):
        source = self.make()
        (source / "private.txt").write_text("excluded")
        z = self.root / "demo.zip"
        expected = self.addon("pack", path=source, output=z)
        with zipfile.ZipFile(z) as f:
            self.assertNotIn("private.txt", f.namelist())
        self.assertEqual(self.addon("import", path=z)["digest"], expected["digest"])
        for i, entry in enumerate(
            [
                "../escape",
                "C:/outside",
                "link\\out",
                "/abs",
                "ADDON.JSON",
                "a/../b",
                "con",
            ]
        ):
            bad = self.root / f"bad{i}.zip"
            with zipfile.ZipFile(bad, "w") as f:
                f.writestr("addon.json", "{}")
                f.writestr(entry, "boom")
            self.assertFalse(
                self.rt.dispatch("addons", "inspect", {"path": str(bad)}).ok
            )
        (source / "addon.json").write_text('{"id":1,"id":2}')
        with self.assertRaises(HarnessError):
            self.addon("inspect", path=source)

    def test_dependency_cycle_and_activation_failure(self):
        for k, d in (("demo.a", "demo.b"), ("demo.b", "demo.a")):
            self.addon("link", path=self.make(k, [d]))
        with self.assertRaises(HarnessError):
            self.addon("plan", id="demo.a")
        digest = self.addon(
            "link", path=self.make("demo.fail", code="raise RuntimeError('top level')")
        )["digest"]
        with self.assertRaises(RuntimeError):
            self.addon("enable", id="demo.fail", trust=digest)
        self.assertFalse(self.rt.addons.records["demo.fail"]["enabled"])

    def test_resource_leases_and_ownership(self):
        self.addon("link", path=self.make())
        owners = [self.rt.addons.host("demo.content", name) for name in ("a", "b")]
        for host in owners:
            host.reserve("shared-read", True)
        owners[0].reserve("file")
        with self.assertRaises(HarnessError):
            owners[1].reserve("file")
        self.rt.addons.cleanup(owners[0].owner)
        self.assertEqual(self.rt.addons.leases["shared-read"], {owners[1].owner})
        owners[1].reserve("file")

    def test_guard_restart_and_takeover_in_flight(self):
        def submit():
            ticket.get()[1]["sent"] = True
            self.control.command("takeover", {})
            raise TimeoutError

        with self.assertRaises(HarnessError) as raised:
            self.control.write("lua", "eval", {"guard": self.guard}, submit)
        self.assertEqual(raised.exception.code.value, "EFFECT_UNKNOWN")
        with self.assertRaises(HarnessError):
            self.control.write("lua", "eval", {"guard": self.guard}, self.fail)
        self.rt.close()
        with CapabilityRuntime(self.root, mode="resident") as new:
            self.assertFalse(new.control.snapshot()["residuals"])
            self.assertEqual(
                new.control.command("history", {"session_epoch": "42"})["operations"][
                    0
                ]["effect"],
                "unknown",
            )
            self.assertEqual(new.control.mode, "observe")

    def test_stale_expired_duplicate_and_cancel_before_send(self):
        for extra in (
            {"session_epoch": "43"},
            {"ttl_ms": -1},
            {"generation": 0},
            {"workspace_id": "elsewhere"},
        ):
            with self.assertRaises(HarnessError):
                self.control.write(
                    "lua", "eval", {"guard": {**self.guard, **extra}}, self.fail
                )
        result = self.control.write(
            "lua", "eval", {"guard": self.guard}, lambda: {"result": 1}
        )
        self.assertEqual(result["effect"], "unverified")
        with self.assertRaises(HarnessError):
            self.control.write("lua", "eval", {"guard": self.guard}, self.fail)

        def last_read():
            self.control.command("stop", {})
            return "42"

        self.control.identify = last_read
        with self.assertRaises(HarnessError):
            self.control.write(
                "lua",
                "eval",
                {"guard": {**self.guard, "operation_id": "late"}},
                self.fail,
            )

    def test_wait_backlog_disconnect_cancel_and_same_name_reload(self):
        page = [{"id": 4, "session_id": "42"}]
        status = {"session_id": "42", "stored_events": 5, "stream": "connected"}
        entered = threading.Event()

        def dispatch(p, c, a=None):
            if c == "query":
                entered.set()
            return ResultEnvelope.success(
                request_id="x",
                plugin=p,
                command=c,
                data=status if c == "status" else {"events": page},
            )

        self.rt.dispatch = dispatch

        def wait():
            return self.control.wait("wait", {"after_id": 3, "timeout": 2}, "w")

        self.assertEqual(wait()["after_id"], 4)
        page.clear()
        status["stream"] = "closed"
        self.assertEqual(wait()["reason"], "disconnected")
        status["stream"] = "connected"
        entered.clear()
        output = []
        thread = threading.Thread(target=lambda: output.append(wait()))
        thread.start()
        self.assertTrue(entered.wait(1))
        self.control.wait("cancel", {"wait_id": "w"}, "c")
        thread.join(1)
        self.assertEqual(output[0]["reason"], "cancelled")
        status["session_id"] = "43"
        self.assertEqual(wait()["reason"], "session_changed")

    def test_only_one_resident_and_repeated_cleanup(self):
        with acquire(self.root, "claim.lock"), self.assertRaises(HarnessError):
            acquire(self.root, "claim.lock")
        r = self.addon("link", path=self.make())
        for _ in range(100):
            self.addon("enable", id=r["id"], trust=r["digest"])
            self.addon("disable", id=r["id"])
        self.assertFalse(self.rt.addons.leases)
        self.assertFalse(self.rt.addons.hosts)

    def test_observation_preserves_requirements_and_revokes_on_loss(self):
        replies = {
            "GetTime": {"time": 0},
            "GetMissionName": {"name": "Sample"},
            "GetPaused": {"paused": False},
            "GetTheatre": {"theatre": "Caucasus"},
            "Get": {"unit": {"name": "Flight-1"}},
            "GetPlayerUnits": {
                "units": [{"name": "Flight-1", "player_name": "private"}]
            },
            "GetMissionFilename": {"name": r"D:\Private\Sample.miz"},
        }
        self.control.rpc = lambda service, method, **kw: replies[method]
        attached = self.control.observe(
            {"units": ["Flight-1"], "expect": {"theatre": "Caucasus"}}, attach=True
        )
        self.assertTrue(attached["ready"])
        self.assertEqual(attached["mission_file"], "Sample.miz")
        self.assertNotIn("private", json.dumps(attached).lower())
        replies["Get"] = {}
        stale = self.control.observe()
        self.assertFalse(stale["ready"])
        self.assertEqual(stale["mode"], "observe")
        with self.assertRaises(HarnessError):
            self.control.write("grpc", "call", {"guard": self.guard}, self.fail)

    def test_dormant_restart_conflicts_and_rollback(self):
        marker = self.root / "marker"
        dormant = self.make(
            "demo.dormant",
            code=f"""from pathlib import Path
Path({str(marker)!r}).touch()
PLUGIN_API_VERSION=1
PLUGIN_NAME="demo.dormant"
def invoke(host,c,a):return 0
""",
        )
        self.addon("inspect", path=dormant)
        item = self.addon("import", path=dormant)
        self.addon("plan", id=item["id"])
        with self.assertRaises(HarnessError):
            self.addon("import", path=dormant)
        self.rt.close()
        with CapabilityRuntime(self.root, mode="resident") as rt:
            rt.dispatch("addons", "list")
            rt.dispatch("doctor", "status")
            self.assertFalse(marker.exists())
            self.assertFalse(rt.addons.hosts)
        self.assertFalse(marker.exists())

    def test_partial_activation_rolls_back_dependencies_and_workers(self):
        provider = self.make(
            "demo.provider",
            code="""PLUGIN_NAME='demo.provider'
PLUGIN_API_VERSION=1
PLUGIN_RUNTIME='resident'
def start(host):
    host.reserve('worker')
    host.start_background('hold',lambda stop:stop.wait(5))
def invoke(host,c,a):return True
""",
        )
        p = self.addon("import", path=provider)
        consumer = self.make(
            "demo.consumer",
            ["demo.provider"],
            code="raise RuntimeError('probe failed')",
        )
        q = self.addon("import", path=consumer)
        with self.assertRaises(RuntimeError):
            self.addon(
                "enable",
                id=q["id"],
                trust=q["digest"],
                trust_dependencies={p["id"]: p["digest"]},
            )
        self.assertFalse(
            self.rt.addons.leases or self.rt.addons.hosts or self.rt.connected.subs
        )
        self.assertFalse(
            any(
                t["alive"]
                for t in self.rt.background.status("demo.provider/default").values()
            )
        )
        self.assertFalse(any(r["enabled"] for r in self.rt.addons.records.values()))

    def test_provider_conflict_missing_and_incompatible_api(self):
        missing = self.addon(
            "import", path=self.make("demo.missing", ["external.unknown"])
        )
        with self.assertRaises(HarnessError):
            self.addon("plan", id=missing["id"])
        pr = self.addon("import", path=self.make("demo.primary"))
        self.addon("enable", id=pr["id"], trust=pr["digest"])
        path = self.make("demo.secondary") / "addon.json"
        manifest = json.loads(path.read_text())
        path.write_text(json.dumps(dict(manifest, core_api="<2")))
        with self.assertRaises(HarnessError):
            self.addon("inspect", path=path.parent)
        path.write_text(json.dumps(dict(manifest, conflicts=[pr["id"]])))
        other = self.addon("import", path=path.parent)
        with self.assertRaises(HarnessError):
            self.addon("enable", id=other["id"], trust=other["digest"])
        self.assertTrue(self.rt.addons.records[pr["id"]]["enabled"])
        self.assertFalse(self.rt.addons.records[other["id"]]["enabled"])
