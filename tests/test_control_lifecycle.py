"""R4. Pure local control transitions with deterministic RPC checkpoints."""

import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools/src/py"))
from dcs_harness_runtime.control import ticket
from dcs_harness_runtime.resident import CapabilityRuntime
from dcs_harness_runtime.result import HarnessError


class Lifecycle(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.rt = CapabilityRuntime(Path(folder.name), mode="resident")
        self.addCleanup(self.rt.close)
        self.c = self.rt.control
        self.c.monitor = lambda stop: None
        self.sid = "42"
        self.c.identify = lambda: self.sid
        self.data = {
            "GetMissionName": {"name": "Sample"},
            "GetTime": {"time": 0},
            "GetPaused": {"paused": True},
            "Get": {"unit": {"name": "player", "id": 3, "type": "A"}},
        }
        self.c.rpc = lambda service, method, **kw: self.data.get(method, {})
        self.criteria = {"units": ["player"], "expect": {"mission": "Sample"}}
        self.attached = self.c.observe(self.criteria, attach=True)

    def grant(self):
        return self.c.command("resume", self.c.snapshot())

    def test_observer_cannot_upgrade_via_pause(self):
        self.c.command("pause", {})
        self.assertEqual(self.grant()["mode"], "observe")

    def test_identity_and_original_criteria(self):
        with self.assertRaises(HarnessError):
            self.c.command("resume", {**self.attached, "workspace_id": "elsewhere"})
        self.grant()
        self.c.command("pause", {})
        self.data["Get"]["unit"]["type"] = "B"
        with self.assertRaises(HarnessError):
            self.grant()
        self.assertNotEqual(self.c.mode, "active")

    def test_muted_pause_and_old_guard(self):
        guard = self.grant()
        self.c.command("mute", {})
        once = self.c.command("pause", {})
        self.assertEqual(once["generation"], self.c.command("pause", {})["generation"])
        self.assertTrue(self.grant()["muted"])
        with self.assertRaises(HarnessError):
            self.c.write(
                "lua", "eval", {"guard": dict(guard, operation_id="old")}, self.fail
            )

    def test_terminal_priority_and_reattach(self):
        self.grant()
        for command, mode in [("takeover", "takeover"), ("stop", "stopped")]:
            first = self.c.command(command, {})
            for weaker in ("pause", command):
                current = self.c.command(weaker, {})
                self.assertEqual(
                    (current["mode"], current["generation"]),
                    (mode, first["generation"]),
                )
            with self.assertRaises(HarnessError):
                self.grant()
        self.c.observe(self.criteria, attach=True)
        self.assertEqual(self.grant()["mode"], "active")

    def test_takeover_during_resume(self):
        self.grant()
        self.c.command("pause", {})
        entered, release = threading.Event(), threading.Event()

        def slow():
            entered.set()
            self.assertTrue(release.wait(3))
            return self.sid

        self.c.identify = slow
        with ThreadPoolExecutor(2) as pool:
            resume = pool.submit(self.grant)
            self.assertTrue(entered.wait(1))
            self.assertEqual(
                pool.submit(self.c.command, "takeover", {}).result(1)["mode"],
                "takeover",
            )
            release.set()
            with self.assertRaises(HarnessError):
                resume.result(1)

    def test_disconnect_and_same_name_new_epoch(self):
        self.grant()
        self.c.command("pause", {})
        self.data["GetTime"] = {}
        with self.assertRaises(HarnessError):
            self.grant()
        self.data["GetTime"] = {"time": 0}
        self.sid = "43"
        self.c.observe()
        self.assertIsNone(self.c.granted_epoch)
        with self.assertRaises(HarnessError):
            self.grant()

    def test_final_check_and_late_receipt_matrix(self):
        for stage in ("before_send", "after_send"):
            for command in ("pause", "takeover", "stop"):
                with self.subTest(stage=stage, command=command):
                    if self.c.mode == "paused":
                        self.grant()
                    if self.c.mode in ("takeover", "stopped"):
                        self.c.observe(self.criteria, attach=True)
                    if self.c.mode == "observe":
                        self.grant()
                    op = stage + "-" + command
                    guard = dict(self.c.snapshot(), operation_id=op)
                    waiting, release = threading.Event(), threading.Event()
                    submitted = []

                    def rpc(
                        stage=stage,
                        waiting=waiting,
                        release=release,
                        submitted=submitted,
                        op=op,
                    ):
                        ctl, g = ticket.get()
                        if stage == "before_send":
                            waiting.set()
                            self.assertTrue(release.wait(4))
                        ctl.preflight(g)
                        with ctl.lock:
                            ctl.check(g)
                            g["sent"] = True
                            submitted.append(op)
                        waiting.set()
                        self.assertTrue(release.wait(4))
                        raise TimeoutError()

                    with ThreadPoolExecutor(2) as pool:
                        pending = pool.submit(
                            self.c.write, "lua", "eval", {"guard": guard}, rpc
                        )
                        self.assertTrue(waiting.wait(2))
                        at = time.monotonic()
                        result = pool.submit(self.c.command, command, {}).result(1)
                        elapsed = (time.monotonic() - at) * 1000
                        self.assertIn(op, result["in_flight"])
                        release.set()
                        with self.assertRaises(HarnessError):
                            pending.result(2)
                    row = self.c.operations[op]
                    self.assertEqual(
                        row["effect"],
                        "not_sent" if stage == "before_send" else "unknown",
                    )
                    self.assertEqual(len(submitted), int(stage == "after_send"))
                    with self.assertRaises(HarnessError):
                        self.c.write("lua", "eval", {"guard": guard}, self.fail)
                    print(
                        "R4.3",
                        op,
                        round(elapsed, 3),
                        "ms",
                        row["effect"],
                        "submissions",
                        len(submitted),
                        "replay",
                        0,
                    )

    def test_old_worker_never_borrows_a_new_invocation(self):
        import json

        root = self.rt.repository_root / "fixture"
        root.mkdir()
        (root / "addon.json").write_text(
            json.dumps(
                {
                    "schema": 1,
                    "id": "demo.worker",
                    "version": "1.0.0",
                    "title": "Queue",
                    "provides": ["demo.worker"],
                    "effects": ["mission.write"],
                    "entrypoints": [{"kind": "runtime", "api": 1, "file": "plugin.py"}],
                    "files": ["plugin.py"],
                }
            )
        )
        (root / "plugin.py").write_text("""import threading
PLUGIN_NAME='demo.worker'
PLUGIN_API_VERSION=1
PAUSE_SAFE=True
released=threading.Event()
done=threading.Event()
def invoke(host,command,args):
    if command=='start':
        def old(stop):
            released.wait(2)
            try:host.require_active()
            except Exception as exc:done.set() if exc.code.value=='WRITE_REVOKED' else None
        host.start_background("old",old)
    else:
        host.require_active()
        released.set()
        return done.wait(1)
""")
        item = self.rt.addons.invoke("import", {"path": root})
        key = item["id"]
        self.rt.addons.invoke("enable", {"id": key, "trust": item["digest"]})

        def run(command):
            return self.rt.addons.invoke(
                "run",
                {
                    "id": key,
                    "command": command,
                    "guard": dict(self.grant(), operation_id=command),
                },
            )

        run("start")
        self.c.command("pause", {})
        self.assertTrue(run("release"))
        self.assertEqual(len(self.rt.addons.hosts), 1)
        self.assertEqual(
            self.c.command("stop", {})["cleanup"]["owners"],
            {"demo.worker/default": "stopped"},
        )
        self.assertFalse(self.rt.addons.hosts)

    def test_stop_kills_only_owned_process_and_reports_uncooperative_worker(self):
        import json

        root = self.rt.repository_root / "worker"
        root.mkdir()
        (root / "addon.json").write_text(
            json.dumps(
                {
                    "schema": 1,
                    "id": "demo.process",
                    "version": "1.0.0",
                    "title": "Process",
                    "provides": ["demo.process"],
                    "effects": ["process.restart"],
                    "entrypoints": [{"kind": "runtime", "api": 1, "file": "plugin.py"}],
                    "files": ["plugin.py"],
                }
            )
        )
        (root / "plugin.py").write_text("""import sys,threading
PLUGIN_NAME='demo.process'
PLUGIN_API_VERSION=1
gate=threading.Event()
def invoke(host,command,args):
    host.start_background('blocked',lambda stop:gate.wait(6))
    return host.run([sys.executable,'-c','import time;time.sleep(10)'],cwd=host.workspace,managed=True)
""")
        item = self.rt.addons.invoke("import", {"path": root})
        key = item["id"]
        self.rt.addons.invoke("enable", {"id": key, "trust": item["digest"]})
        mod = self.rt.addons.module(key)
        host = self.rt.addons.host(key, "default")
        with ThreadPoolExecutor(1) as pool:
            task = pool.submit(
                self.rt.addons.invoke,
                "run",
                {
                    "id": key,
                    "command": "go",
                    "guard": dict(self.grant(), operation_id="spawn"),
                },
            )
            try:
                end = time.monotonic() + 3
                while not host.processes and not task.done() and time.monotonic() < end:
                    time.sleep(0.01)
                self.assertTrue(host.processes)
                pause = self.c.command("pause", {})
                self.assertEqual(
                    pause["addons"]["review"][host.owner], "restart_required"
                )
                self.assertTrue(host.revoked.is_set())
                stop = self.c.command("stop", {})
                self.assertEqual(
                    stop["cleanup"]["owners"][host.owner], "restart_required"
                )
                with self.assertRaises(HarnessError) as err:
                    task.result(2)
                self.assertEqual(err.exception.code.value, "EFFECT_UNKNOWN")
                self.assertFalse(host.processes)
            finally:
                mod.gate.set()
        self.assertEqual(self.rt.addons.cleanup(host.owner), "disabled")

    def test_stale_observation_cannot_extend_control(self):
        self.grant()
        pause = self.c.command("pause", {})
        self.c.facts["checked_at"] -= 31
        self.assertFalse(self.c.snapshot()["can_resume"])
        with self.assertRaises(HarnessError):
            self.c.command("resume", pause)
        self.c.observe()
        self.assertTrue(self.c.snapshot()["can_resume"])
        self.c.command("takeover", {})
        self.assertFalse(self.c.snapshot()["can_resume"])
        with self.assertRaises(HarnessError):
            self.c.command("resume", pause)
