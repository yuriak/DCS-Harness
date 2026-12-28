"""A08/A11/A14/A15/A17/A20. No native client, DCS or user files."""

import importlib.util
import json
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/src/py"))
from dcs_harness_runtime.connected import Connected
from dcs_harness_runtime.result import HarnessError


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        p = Path(directory.name)
        spec = importlib.util.spec_from_file_location(
            "transport_fixture", ROOT / "tests/fixtures/transport.stub/bridge.py"
        )
        self.bridge = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.bridge)
        self.control = SimpleNamespace(
            epoch="42",
            generation=1,
            mode="observe",
            workspace_id="w",
            resident_instance_id="r",
            muted=False,
            mission_time=7,
            facts={"reachable": True},
        )
        self.runtime = SimpleNamespace(
            repository_root=p,
            context=SimpleNamespace(runtime_root=p / "v2"),
            control=self.control,
            background=Mock(),
            addons=SimpleNamespace(module=lambda provider: self.bridge),
        )
        self.c = Connected(self.runtime)
        self.now = 10
        self.c.clock = lambda: self.now
        self.c.start()
        self.addCleanup(self.c.close)
        self.scope = {"owner": "demo.test/r1", "session_epoch": "42"}

    def pair(self, **options):
        a = {
            **self.scope,
            "client_session": "primary",
            "workspace_id": "w",
            "provider": "transport.stub",
            "allow_fixed_notification": True,
            "options": options,
        }
        ticket = self.c.invoke("agent", "pair", a)
        self.auth = self.c.invoke(
            "agent",
            "connect",
            {"ticket": ticket["ticket"], "client_session": "primary"},
        )
        with self.assertRaises(HarnessError):
            self.c.invoke(
                "agent",
                "connect",
                {"ticket": ticket["ticket"], "client_session": "primary"},
            )
        self.scope.update(
            binding_id=self.auth["binding_id"], generation=self.auth["generation"]
        )
        self.assertNotIn(self.auth["credential"], json.dumps(self.c.snapshot()))

    def add(self, source="emit", **extra):
        return self.c.invoke(
            "subscriptions", "add", dict(self.scope, source=source, **extra)
        )

    def emit(self):
        self.c.invoke(
            "subscriptions",
            "emit",
            dict(self.scope, action="finished", data={"text": "Never paste this!"}),
        )

    def test_merging_lease_gap_receipt_and_owner(self):
        self.pair(pull=True)
        self.assertEqual(self.add(), self.add())
        self.add(source="events", filter={"event_type": ["kill", "hit"]})
        for _ in range(100):
            self.emit()
        self.now += 0.1
        with ThreadPoolExecutor(2) as pool:
            received = list(
                pool.map(
                    lambda _: self.c.invoke(
                        "agent",
                        "deliver",
                        dict(self.auth, method="native_notification"),
                    ),
                    range(2),
                )
            )
        self.assertEqual(sum("text" in r for r in received), 1)
        self.assertNotIn("Never paste", json.dumps(received))
        first = self.c.invoke(
            "inbox", "wait", dict(self.scope, timeout_s=0, lease_s=1)
        )["deliveries"][0]
        self.assertEqual(
            (first["count"], len(first["refs"]), first["gap"]), (100, 10, True)
        )
        self.assertFalse(self.c.invoke("inbox", "claim", self.scope)["deliveries"])
        self.now += 2
        second = self.c.invoke("inbox", "claim", self.scope)["deliveries"][0]
        with self.assertRaises(HarnessError):
            self.c.invoke("inbox", "ack", dict(first, receipt="handled"))
        ack = self.c.invoke("inbox", "ack", dict(second, receipt="handled"))
        self.assertEqual(
            ack, self.c.invoke("inbox", "ack", dict(second, receipt="ignored"))
        )
        self.assertEqual(self.c.snapshot()["subscriptions"][0]["merged"], 99)

    def test_binding_isolation_and_takeover(self):
        self.pair(pull=True)
        self.add()
        self.emit()
        for key, value in [
            ("binding_id", "other"),
            ("generation", 0),
            ("credential", "wrong"),
        ]:
            with self.subTest(key=key), self.assertRaises(HarnessError):
                self.c.invoke(
                    "agent",
                    "deliver",
                    {**self.auth, key: value, "method": "native_notification"},
                )
        self.control.mode = "takeover"
        self.c.revoke()
        with self.assertRaises(HarnessError):
            self.c.invoke("agent", "heartbeat", self.auth)
        self.assertEqual(self.c.snapshot()["pending"], 0)

    def test_wait_suppresses_notification_and_survives_restart_read_only(self):
        self.pair(pull=True)
        self.add()
        self.emit()
        claimed = self.c.invoke("inbox", "wait", dict(self.scope, timeout_s=0))
        self.assertEqual(claimed["deliveries"][0]["attempt"], "suppressed")
        self.c.close()
        recovered = Connected(self.runtime)
        recovered.start()
        self.addCleanup(recovered.close)
        self.assertEqual(recovered.snapshot()["mode"], "Passive")
        old = recovered.invoke("inbox", "list", {})["deliveries"][0]
        self.assertEqual(old["state"], "claimed")
        self.assertTrue(old["history_only"])
        self.assertEqual(recovered.snapshot()["historical_unfinished"], 1)
        self.assertEqual(recovered.snapshot()["pending"], 0)
        self.c = recovered
        self.scope = {"owner": "demo.test/r1", "session_epoch": "42"}
        self.pair(pull=True)
        self.assertFalse(self.c.invoke("inbox", "claim", self.scope)["deliveries"])
        with self.assertRaises(HarnessError):
            self.c.invoke("inbox", "ack", {**old, **self.scope, "receipt": "handled"})
        self.assertFalse(self.bridge.sent)

    def test_pending_passive_batch_retained_after_close(self):
        self.add()
        self.emit()
        self.c.close()
        recovered = Connected(self.runtime)
        recovered.start()
        self.addCleanup(recovered.close)
        self.assertEqual(
            recovered.invoke("inbox", "list", {})["deliveries"][0]["state"], "pending"
        )
        self.assertFalse(recovered.invoke("inbox", "claim", self.scope)["deliveries"])

    def test_control_can_revoke_between_pull_and_print(self):
        self.pair(pull=True)
        self.add()
        self.emit()
        self.now += 0.1
        args = dict(self.auth, method="native_notification")
        grant = self.c.invoke("agent", "deliver", args)
        self.control.muted = True
        with self.assertRaises(HarnessError):
            self.c.invoke("agent", "deliver", {**args, "confirm": grant["delivery_id"]})

    def test_busy_boundary_competes_with_monitor(self):
        self.pair(pull=True, state="active")
        self.add()
        self.emit()
        self.now += 0.1
        self.assertEqual(
            self.c.invoke(
                "agent", "deliver", dict(self.auth, method="native_notification")
            )["reason"],
            "timeout",
        )
        self.assertIn(
            "text",
            self.c.invoke("agent", "deliver", dict(self.auth, method="tool_boundary")),
        )
        self.c.invoke("agent", "heartbeat", dict(self.auth, state="idle"))
        self.assertEqual(
            self.c.invoke(
                "agent", "deliver", dict(self.auth, method="native_notification")
            )["reason"],
            "timeout",
        )

    def test_unknown_no_retry_and_no_target_ambiguity(self):
        self.pair(state="active", fail_after_submit=True)
        self.add()
        self.emit()
        self.now += 0.2
        stop = Mock()
        stop.is_set.side_effect = [False, True]
        self.c._worker(stop)
        self.assertEqual(self.bridge.sent[0][0], "native_steer")
        self.assertEqual(self.c.snapshot()["deliveries"][0]["attempt"], "unknown")
        self.now += 61
        self.assertEqual(self.c.invoke("agent", "status", {})["mode"], "Passive")

    def test_timer_and_foreign_session(self):
        self.add("timer", clock="simulation", delay_s=2)
        self.add("timer", clock="monotonic", delay_s=2)
        self.add("events", filter={"min_id": 1, "event_type": "hit"})
        self.runtime.dispatch = Mock(
            return_value=SimpleNamespace(
                ok=True,
                data={
                    "events": [
                        {"session_id": 41, "id": 500, "event_type": "hit"},
                        {"session_id": 42, "id": 1, "event_type": "hit"},
                    ]
                },
            )
        )
        stop = Mock()
        stop.is_set.side_effect = [False, True]
        self.now += 10
        self.c._collect(stop)
        self.assertEqual(self.c.snapshot()["pending"], 2)
        self.control.mission_time = 9
        stop.is_set.side_effect = [False, True]
        self.c._collect(stop)
        self.assertEqual(self.c.snapshot()["pending"], 3)

    def test_concurrent_wait_cancel_and_delivery_claim(self):
        self.add()
        entered = threading.Event()
        original = self.c.cv.wait

        def ready(timeout):
            entered.set()
            return original(timeout)

        self.c.cv.wait = ready
        with ThreadPoolExecutor(2) as pool:
            waiting = pool.submit(self.c.invoke, "inbox", "wait", self.scope)
            self.assertTrue(entered.wait(1))
            self.c.invoke("inbox", "cancel", {})
            self.assertEqual(waiting.result(timeout=1)["reason"], "cancelled")
            self.emit()
            results = list(
                pool.map(
                    lambda _: self.c.invoke("inbox", "claim", self.scope), range(2)
                )
            )
            self.assertEqual(sum(len(r["deliveries"]) for r in results), 1)

    def test_expiry_and_unknown_filter(self):
        self.add()
        with self.assertRaises(HarnessError):
            self.add("events", filter={"script": "unsafe"})
        self.emit()
        self.now += 20
        self.assertEqual(
            self.c.invoke("inbox", "list", {})["deliveries"][0]["state"], "expired"
        )
