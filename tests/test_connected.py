"""A08/A11/A14/A15/A17/A20. No native client, DCS or user files."""

import importlib.util
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/src/py"))
from dcs_harness_runtime.addons import Addons
from dcs_harness_runtime.connected import Connected
from dcs_harness_runtime.control import Control
from dcs_harness_runtime.event_store import EventStore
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
            dispatch=Mock(
                return_value=SimpleNamespace(
                    ok=True, data={"session_id": "42", "after_id": 0}
                )
            ),
            addons=SimpleNamespace(module=lambda provider: self.bridge),
        )
        self.c = Connected(self.runtime)
        self.now = 10
        self.c.clock = lambda: self.now
        self.c.utc = lambda: 1800000000.0
        self.c.start()
        self.addCleanup(self.c.close)
        self.scope = {"owner": "demo.test/r1", "session_epoch": "42"}

    def stamp(self, age=0):
        return datetime.fromtimestamp(self.c.utc() - age, UTC).isoformat()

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
                        {
                            "session_id": 42,
                            "id": 1,
                            "event_type": "hit",
                            "received_at": self.stamp(),
                        },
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

    def collect(self):
        stop = Mock()
        stop.is_set.side_effect = [False, True]
        self.c._collect(stop)

    def test_boundary_race_idempotence_and_old_callback(self):
        entered, release = threading.Event(), threading.Event()

        def dispatch(plugin, cmd, args):
            if cmd == "boundary":
                entered.set()
                release.wait(2)
                return SimpleNamespace(
                    ok=True, data={"session_id": "42", "after_id": 100}
                )
            return SimpleNamespace(
                ok=True,
                data={
                    "events": [
                        {"id": 101, "session_id": "42", "received_at": self.stamp()}
                    ]
                },
            )

        self.runtime.dispatch = Mock(side_effect=dispatch)
        with ThreadPoolExecutor(2) as pool:
            futures = [
                pool.submit(self.add, "events", cursor={"after_id": 0})
                for _ in range(2)
            ]
            self.assertTrue(entered.wait(2))
            release.set()
            a, b = [f.result(timeout=3) for f in futures]
        self.assertEqual(
            (a["instance_id"], a["live_after_id"]), (b["instance_id"], 100)
        )
        self.assertTrue(a["replay"]["history_only"])
        self.collect()
        self.assertEqual(self.add("events", cursor={"after_id": 0})["cursor"], 101)
        self.assertEqual(self.runtime.dispatch.call_count, 2)
        self.assertEqual(len(self.c.box), 1)
        sid = a["subscription_id"]
        old = self.c.subs[sid]
        self.c.invoke("subscriptions", "remove", dict(self.scope, subscription_id=sid))
        self.runtime.dispatch = Mock(
            return_value=SimpleNamespace(
                ok=True, data={"session_id": "42", "after_id": 102}
            )
        )
        fresh = self.add("events", cursor={"after_id": 0})
        self.assertNotEqual(fresh["instance_id"], old["instance_id"])
        self.assertEqual(fresh["cursor"], 102)
        with self.assertRaises(HarnessError):
            self.add("events", cursor={"after_id": 103})
        self.runtime.dispatch.return_value.ok = False
        with self.assertRaises(HarnessError):
            self.add("events")
        self.runtime.dispatch.return_value = SimpleNamespace(
            ok=True, data={"session_id": "43", "after_id": 102}
        )
        with self.assertRaises(HarnessError):
            self.add("events")

    def test_arrival_age_timezone_and_independent_pages(self):
        a = self.add("events")
        rows = [
            {"session_id": "42", "id": i + 1, "received_at": stamp}
            for i, stamp in enumerate(
                [
                    self.stamp(14),
                    self.stamp(15),
                    self.stamp(16),
                    None,
                    "bad",
                    "2025-01-01T00:00:00",
                    self.stamp(-1),
                    self.stamp(),
                ]
            )
        ]
        rows += [
            {"session_id": "42", "id": i, "received_at": self.stamp(17)}
            for i in range(9, 302)
        ]

        def ledger(plugin, cmd, args):
            if cmd == "boundary":
                return SimpleNamespace(
                    ok=True, data={"session_id": "42", "after_id": 300}
                )
            return SimpleNamespace(
                ok=True,
                data={"events": [r for r in rows if r["id"] > args["after_id"]][:256]},
            )

        self.runtime.dispatch = ledger
        b = self.add("events", cursor={"after_id": 32}, delivery={"ttl_ms": 500})
        rows[-1]["received_at"] = self.stamp(0.1)
        self.collect()
        s = self.c.subs[a["subscription_id"]]
        self.assertEqual(s["cursor"], 256)
        self.assertEqual(self.c.subs[b["subscription_id"]]["cursor"], 301)
        self.assertEqual(
            (s["suppressed"]["invalid_time"], s["suppressed"]["future_time"]), (3, 1)
        )
        self.assertEqual([r["first_id"] for r in self.c.box.values()], [1, 8, 301])
        first, last = list(self.c.box.values())[::2]
        self.assertAlmostEqual(first["deadline"], 11)
        self.assertAlmostEqual(last["deadline"], 10.4, places=5)
        self.c.utc = lambda: 1500000000
        self.now += 1
        self.assertEqual(
            [
                r["first_id"]
                for r in self.c.invoke("inbox", "claim", self.scope)["deliveries"]
            ],
            [8],
        )

    def test_pause_and_mute_do_not_replay_or_renew(self):
        self.pair(pull=True)
        self.add()
        self.add("timer", clock="monotonic", delay_s=2)
        self.add("timer", clock="simulation", delay_s=2)
        self.emit()
        self.now += 0.1
        grant = self.c.invoke(
            "agent", "deliver", dict(self.auth, method="native_notification")
        )
        self.control.generation += 1
        self.control.mode = "paused"
        self.assertEqual(self.c.pause()["subscriptions"], 3)
        self.assertFalse(self.c.invoke("inbox", "claim", self.scope)["deliveries"])
        self.now += 4
        self.control.mode = "observe"
        self.control.generation += 1
        self.c.resume()
        with self.assertRaises(HarnessError):
            self.c.invoke(
                "agent",
                "deliver",
                dict(
                    self.auth,
                    method="native_notification",
                    confirm=grant["delivery_id"],
                ),
            )
        with self.assertRaises(HarnessError):
            self.c.invoke(
                "subscriptions",
                "emit",
                dict(self.scope, action="stale", control_generation=1),
            )
        self.assertEqual(self.c.snapshot()["pending"], 0)
        self.control.mission_time += 2
        self.collect()
        self.assertEqual(self.c.snapshot()["pending"], 1)
        self.control.muted = True
        self.c.mute(True)
        self.emit()
        self.c.mute(False)
        self.control.muted = False
        self.now += 2
        self.assertEqual(
            self.c.invoke(
                "agent", "deliver", dict(self.auth, method="native_notification")
            )["reason"],
            "timeout",
        )
        self.assertEqual(
            len(self.c.invoke("inbox", "claim", self.scope)["deliveries"]), 2
        )

    def test_pause_during_connect_and_ticket_expiry(self):
        args = dict(
            self.scope,
            client_session="primary",
            workspace_id="w",
            provider="transport.stub",
            allow_fixed_notification=True,
        )

        def ticket():
            return dict(self.c.invoke("agent", "pair", args), client_session="primary")

        old = ticket()
        self.now += 61
        with self.assertRaises(HarnessError):
            self.c.invoke("agent", "connect", old)
        first, second = ticket(), ticket()
        original = self.bridge.heartbeat

        def paused(ep):
            self.control.mode = "paused"
            self.control.generation += 1
            self.c.pause()
            return original(ep)

        self.bridge.heartbeat = paused
        for value in (first, second):
            with self.assertRaises(HarnessError):
                self.c.invoke("agent", "connect", value)
        self.assertFalse(self.c.bindings)

    def test_a15_interrupts(self):
        rt = self.runtime
        rt.mode = "resident"
        rt.context.environment = {}
        rt.status = lambda: {"plugins": {}}
        rt.connected = self.c
        rt.addons = Addons(rt)
        rt.addons.module = lambda _: self.bridge
        ledger = EventStore(rt.repository_root / "ledger.sqlite")
        ledger.initialize()

        def dispatch(plugin, command, args):
            data = (
                {"session_id": "42", "after_id": ledger.high_water()}
                if command == "boundary"
                else {"events": ledger.query(**args)}
            )
            return SimpleNamespace(ok=True, data=data)

        rt.dispatch = dispatch
        for command in ("pause", "takeover", "stop"):
            for point in ("ledger", "reservation", "claim"):
                with self.subTest(command=command, point=point):
                    c = rt.control = self.c.control = self.control = Control(rt)
                    c.workspace_id = "w"
                    c.identify = lambda: "42"
                    c.rpc = lambda service, method, **kw: {
                        "GetMissionName": {"name": "Sample"},
                        "GetTime": {"time": 0},
                        "GetPaused": {"paused": True},
                    }.get(method, {})
                    c.observe({}, attach=True)
                    c.command("resume", c.snapshot())
                    self.scope = {"owner": "demo.test/r1", "session_epoch": "42"}
                    self.pair(pull=True)
                    self.add("events")
                    with ledger.writer() as w:
                        seq = w.append(
                            session_id="42",
                            mission_time=0,
                            event_type="hit",
                            payload={},
                            received_at=self.stamp(),
                        ).event_id
                    if point != "ledger":
                        self.collect()
                    self.now += 2
                    args = dict(self.auth, method="native_notification")
                    if point == "reservation":
                        args["confirm"] = self.c.invoke("agent", "deliver", args)[
                            "delivery_id"
                        ]
                    if point == "claim":
                        row = self.c.invoke("inbox", "claim", self.scope)["deliveries"][
                            0
                        ]
                    started = time.monotonic()
                    c.command(command, {})
                    elapsed = time.monotonic() - started
                    if command == "pause":
                        if point == "claim":
                            self.c.invoke("inbox", "ack", dict(row, receipt="ignored"))
                        c.command("resume", c.snapshot())
                    self.collect()
                    if command == "pause" and point != "reservation":
                        self.assertNotIn(
                            "text", self.c.invoke("agent", "deliver", args)
                        )
                    else:
                        with self.assertRaises(HarnessError):
                            self.c.invoke("agent", "deliver", args)
                    confirmed = sum("confirmed_at" in r for r in self.c.box.values())
                    self.assertEqual(confirmed, 0)
                    self.assertEqual(self.c.snapshot()["pending"], 0)
                    if os.environ.get("DCS_QA_TRACE"):
                        print(
                            "A15",
                            json.dumps(
                                {
                                    "command": command,
                                    "point": point,
                                    "event_id": seq,
                                    "confirmed": confirmed,
                                    "pending": self.c.snapshot()["pending"],
                                    "elapsed_ms": round(elapsed * 1000, 3),
                                    "mode": c.mode,
                                }
                            ),
                        )
                    self.c.revoke()

    def test_faulty_unbind_cannot_delay_control(self):
        self.pair(pull=True)
        entered, release, stop = threading.Event(), threading.Event(), threading.Event()

        def stall(ep):
            entered.set()
            release.wait(3)
            raise RuntimeError("cleanup")

        self.bridge.unbind = stall
        with ThreadPoolExecutor(2) as pool:
            worker = pool.submit(self.c._unbind, stop)
            try:
                revoked = pool.submit(self.c.revoke)
                self.assertEqual(revoked.result(1)["bindings"], 1)
                self.assertTrue(entered.wait(1))
                self.assertEqual(self.c.snapshot()["cleanup_pending"], 1)
                self.assertEqual(self.c.snapshot()["mode"], "Passive")
            finally:
                stop.set()
                release.set()
                with self.c.cv:
                    self.c.cv.notify_all()
            worker.result(2)
        self.assertEqual(self.c.snapshot()["cleanup_errors"], 1)

    def test_interleaved_menu_owners_and_equal_action_do_not_share_a_batch(self):
        state = Mock()
        self.runtime.plugin_handle = lambda name: SimpleNamespace(state=state)
        state.input_status.return_value = "pending"
        state.input_window.return_value = {
            "session_id": "42",
            "dropped_through": 0,
            "scanned": 304,
            "inputs": [
                {
                    "session_id": "42",
                    "interaction_id": owner + ":intent",
                    "action": owner + ":invite",
                    "event_id": i,
                    "received_at": self.stamp(),
                    "input_id": f"42:{i}",
                }
                for i, owner in [(102, "demo.test:r1"), (303, "demo.test:r2")]
            ],
        }
        for owner in ("demo.test/r1", "demo.test/r2"):
            self.add("f10", owner=owner, filter={"action": "invite"})
        self.collect()
        self.assertEqual(
            [(r["owner"], r["first_id"]) for r in self.c.box.values()],
            [("demo.test/r1", 102), ("demo.test/r2", 303)],
        )
        self.assertFalse(self.c.gap)
        self.assertEqual([s["cursor"] for s in self.c.subs.values()], [304, 304])

    def test_remove_rebuild_while_source_read_is_pending(self):
        self.add("events")
        entered, release = threading.Event(), threading.Event()

        def dispatch(plugin, command, args):
            if command == "boundary":
                return SimpleNamespace(
                    ok=True, data={"session_id": "42", "after_id": 1}
                )
            entered.set()
            release.wait(2)
            return SimpleNamespace(
                ok=True,
                data={
                    "events": [
                        {"session_id": "42", "id": 2, "received_at": self.stamp()}
                    ]
                },
            )

        self.runtime.dispatch = dispatch
        with ThreadPoolExecutor(1) as pool:
            old = pool.submit(self.collect)
            try:
                self.assertTrue(entered.wait(1))
                self.c.invoke("subscriptions", "remove", self.scope)
                self.add("events")
            finally:
                release.set()
            old.result(timeout=2)
        self.assertFalse(self.c.box)
        self.collect()
        self.assertEqual(len(self.c.box), 1)
