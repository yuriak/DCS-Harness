"""Opt-in cross-package tests with a private scriptable WebSocket, no user session."""

import json
import os
import sys
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_connected
import test_f10_plugin
from dcs_harness_runtime.addons import Addons
from dcs_harness_runtime.connected import Connected
from dcs_harness_runtime.event_store import EventStore
from dcs_harness_runtime.f10_runtime import F10Scope
from dcs_harness_runtime.result import HarnessError


def load_tests(loader, tests, pattern):
    return (
        tests
        if os.environ.get("DCS_REVIEWED_ADDONS") and os.name == "posix"
        else unittest.TestSuite()
    )


class NativeTests(unittest.TestCase):
    def setUp(self):
        from websockets.sync.server import unix_serve

        self.d = d = test_connected.DeliveryTests()
        d.setUp()
        self.addCleanup(d.doCleanups)
        self.c = d.c
        self.c.utc = time.time
        self.runtime = rt = d.runtime
        rt.connected = self.c
        rt.addons = Addons(rt)
        self.root = rt.repository_root
        self.calls = []
        self.observations = 0
        self.initial = "active"
        self.after = "idle"
        self.latest = "completed"
        self.other = False
        self.reject = False
        self.lose = False
        self.at_start = None
        self.at_recheck = None
        self.socket = self.root / "app.sock"
        server = unix_serve(self.serve, str(self.socket), close_timeout=0.2)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 1)
        self.addCleanup(server.shutdown)
        self.ledger = EventStore(self.root / "events.sqlite")
        self.ledger.initialize()
        self.menu, _ = test_f10_plugin.runtime_state(["42"])
        self.menu._event_reader = lambda cursor, limit: self.ledger.query(
            after_id=cursor, ascending=True, limit=limit
        )
        self.menu.init(F10Scope("mission"), "Demo")
        self.ids = {
            "command_id": "demo.test:r1:item",
            "interaction_id": "demo.test:r1:intent",
            "choice_id": "demo.test:r1:yes",
        }
        self.menu.add_command(
            item_id=self.ids["command_id"],
            parent_id="root:mission",
            name="Invite",
            interaction_id=self.ids["interaction_id"],
            choice_id=self.ids["choice_id"],
            action="demo.test:r1:invite",
            data={},
        )
        rt.plugin_handle = lambda name: SimpleNamespace(state=self.menu)
        rt.dispatch = lambda plugin, command, args: SimpleNamespace(
            ok=True,
            data={"session_id": "42", "after_id": self.ledger.high_water()}
            if command == "boundary"
            else {"events": self.ledger.query(**args)},
        )
        self.install("agent.codex")

    def install(self, key):
        record = self.runtime.addons.invoke(
            "import", {"path": Path(os.environ["DCS_REVIEWED_ADDONS"]) / key}
        )
        self.runtime.addons.invoke("enable", {"id": key, "trust": record["digest"]})

    def serve(self, ws):
        for raw in ws:
            req = json.loads(raw)
            m = req["method"]
            args = req.get("params", {})
            if m == "initialized":
                continue
            self.calls.append((m, args))
            reply = {"id": req["id"]}
            if m == "initialize":
                result = {}
            elif m == "thread/loaded/list":
                result = {"data": ["main"]}
            elif m == "thread/read":
                self.observations += 1
                self.observed = (
                    self.initial
                    if self.observations < 3 + int(self.reject)
                    else self.after
                )
                result = {
                    "thread": {
                        "id": "main",
                        "source": "cli",
                        "cwd": str(self.root),
                        "status": {"type": self.observed, "activeFlags": []},
                    }
                }
            elif m == "thread/turns/list":
                if self.observed == "idle" and self.at_recheck:
                    self.at_recheck()
                result = {
                    "data": [
                        {
                            "id": "T2"
                            if self.other and self.observed == "idle"
                            else "T",
                            "status": self.latest
                            if self.observed == "idle"
                            else "inProgress",
                        }
                    ]
                }
            elif m == "turn/steer":
                if self.reject:
                    reply["error"] = {
                        "code": -32600,
                        "message": "no active turn to steer",
                    }
                result = {"turnId": "T"}
            elif m == "turn/start":
                if self.at_start:
                    self.at_start()
                if self.lose:
                    ws.close()
                    return
                result = {"turn": {"id": "new"}}
            else:
                raise AssertionError(m)
            if "error" not in reply:
                reply["result"] = result
            ws.send(json.dumps(reply))

    def connect(self, provider="agent.codex", session="main"):
        self.scope = {"owner": "demo.test/r1", "session_epoch": "42"}
        options = (
            {"dedicated_thread": True, "socket": str(self.socket)}
            if provider == "agent.codex"
            else {"transport": "native_notification", "instance": "a" * 32}
        )
        ticket = self.c.invoke(
            "agent",
            "pair",
            dict(
                self.scope,
                client_session=session,
                provider=provider,
                workspace_id="w",
                allow_fixed_notification=True,
                options=options,
            ),
        )
        self.auth = self.c.invoke(
            "agent", "connect", dict(ticket, client_session=session)
        )
        self.scope.update(
            binding_id=self.auth["binding_id"], generation=self.auth["generation"]
        )
        self.d.scope = self.scope

    def append(self):
        with self.ledger.writer() as writer:
            return writer.append(
                session_id="42",
                mission_time=5,
                event_type="mission_command",
                payload={
                    "mission_command": {
                        "details": {"source": "dcs_harness", **self.ids}
                    }
                },
            ).event_id

    def run_once(self):
        stop = Mock()
        stop.is_set.side_effect = [False, True]
        self.c._worker(stop)

    def submits(self):
        return [(m, a) for m, a in self.calls if m.startswith("turn/")]

    def prepare(self, **policy):
        self.connect()
        self.d.add(delivery=policy)
        self.d.emit()
        self.d.now += 0.1

    def test_x2_reconnect_replay_handoff_and_restart(self):
        self.connect()
        self.d.add("f10")
        self.append()
        self.menu.poll_inputs_once()
        self.menu.acknowledge(["42:1"])
        self.c.invoke("agent", "disconnect", self.auth)
        self.append()
        self.menu.poll_inputs_once()
        for _ in range(98):
            self.append()
        self.connect()
        self.observations = 1
        sub = self.d.add("f10", cursor={"after_id": 0}, filter={"action": "invite"})
        self.assertEqual(sub["replay"]["through_id"], 100)
        self.assertEqual(
            len(self.ledger.query(after_id=0, ascending=True, limit=100)), 100
        )
        self.menu.poll_inputs_once()
        self.d.collect()
        self.assertFalse(self.c.box)
        self.assertFalse(self.submits())
        self.assertEqual(self.append(), 101)
        self.menu.poll_inputs_once()
        self.d.collect()
        self.d.now += 0.1
        self.run_once()
        self.assertEqual([m for m, _ in self.submits()], ["turn/start"])
        row = json.loads(self.c.db.execute("SELECT body FROM batches").fetchone()[0])
        self.assertEqual(
            (row["first_id"], row["attempt"], row["handoff"]),
            (101, "accepted", "not_sent"),
        )
        self.assertEqual([a["sent"] for a in row["attempts"]], [False, True])
        args = self.submits()[0][1]
        self.assertEqual(args["threadId"], "main")
        self.assertEqual(
            args["toolOutput"]["output"],
            f"[DCS] Inbox {row['binding_id']}/{row['delivery_id']} (1). Check current session before acting.",
        )
        with ThreadPoolExecutor(2) as pool:
            results = list(
                pool.map(
                    lambda _: self.c.invoke("inbox", "claim", self.scope), range(2)
                )
            )
        winners = [d for result in results for d in result["deliveries"]]
        self.assertEqual(len(winners), 1)
        self.c.invoke("inbox", "ack", dict(winners[0], receipt="handled"))
        self.assertEqual(self.menu.input_status("42", "42:101"), "pending")
        self.c.close()
        self.c = Connected(self.runtime)
        self.c.start()
        self.addCleanup(self.c.close)
        self.run_once()
        self.assertEqual(len(self.submits()), 1)
        item = self.c.invoke("inbox", "list", {})["deliveries"][0]
        self.assertTrue(item["history_only"])
        self.assertEqual(item["state"], "acked")
        if os.environ.get("DCS_QA_TRACE"):
            print(
                "X2",
                json.dumps(
                    {
                        "replay": 100,
                        "old_wakes": 0,
                        "new_input": 101,
                        "attempts": item["attempts"],
                        "claims": len(winners),
                        "state": item["state"],
                        "history_only": item["history_only"],
                        "rpc": [m for m, _ in self.calls],
                    }
                ),
            )

    def test_real_refusal_and_lost_start(self):
        self.reject = True
        self.lose = True
        self.prepare()
        self.run_once()
        self.run_once()
        self.assertEqual([m for m, _ in self.submits()], ["turn/steer", "turn/start"])
        self.assertEqual(self.submits()[0][1]["expectedTurnId"], "T")
        self.assertEqual(self.observations, 4)
        row = json.loads(self.c.db.execute("SELECT body FROM batches").fetchone()[0])
        self.assertEqual(
            [a["outcome"] for a in row["attempts"]], ["refused", "unknown"]
        )
        self.assertEqual(len(next(iter(self.c.bindings.values()))["history"]), 1)

    def test_takeover_while_blocked_and_late_reply(self):
        entered, release = threading.Event(), threading.Event()
        self.at_start = lambda: (entered.set(), release.wait(2))
        self.prepare()
        with ThreadPoolExecutor(2) as pool:
            run = pool.submit(self.run_once)
            try:
                self.assertTrue(entered.wait(2))
                self.d.control.mode = "takeover"
                self.d.control.generation += 1
                pool.submit(self.c.revoke).result(timeout=0.5)
            finally:
                release.set()
            run.result(2)
        row = next(iter(self.c.box.values()))
        self.assertEqual(row["state"], "revoked")
        self.assertTrue(row["attempts"][-1]["late"])
        self.assertEqual(len(self.submits()), 1)

    def test_no_steer_or_start_for_other_completed_turn(self):
        self.other = True
        self.prepare()
        self.run_once()
        self.assertFalse(self.submits())

    def test_recheck_then_claim(self):
        self.prepare()
        self.at_recheck = lambda: self.c.invoke("inbox", "claim", self.scope)
        self.run_once()
        self.assertFalse(self.submits())
        self.assertEqual(next(iter(self.c.box.values()))["state"], "claimed")

    def test_ack_blocks_claude_confirmation(self):
        self.install("agent.claude")
        self.connect("agent.claude")
        self.c.invoke("agent", "heartbeat", dict(self.auth, state="idle"))
        self.d.add("f10")
        self.append()
        self.menu.poll_inputs_once()
        self.d.collect()
        self.d.now += 0.1
        args = dict(self.auth, method="native_notification")
        grant = self.c.invoke("agent", "deliver", args)
        self.menu.acknowledge(["42:1"])
        with self.assertRaises(HarnessError):
            self.c.invoke("agent", "deliver", dict(args, confirm=grant["delivery_id"]))
        self.assertFalse(self.c.invoke("inbox", "claim", self.scope)["deliveries"])
        self.assertEqual(
            next(iter(self.c.box.values()))["source_reason"], "acknowledged"
        )

    def test_claude_pipes_two_terminals_and_revocation(self):
        import subprocess
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        self.install("agent.claude")
        self.connect("agent.claude", "session-one")
        first = self.auth
        self.d.add(delivery={"cooldown_ms": 0})
        self.d.emit()
        self.d.now += 1
        self.connect("agent.claude", "session-two")
        self.c.invoke("agent", "heartbeat", dict(self.auth, state="idle"))
        self.assertNotIn(
            "text",
            self.c.invoke(
                "agent", "deliver", dict(self.auth, method="native_notification")
            ),
        )
        self.auth = first
        self.scope.update(
            binding_id=first["binding_id"], generation=first["generation"]
        )
        self.d.scope = self.scope
        auth = {k: first[k] for k in ("binding_id", "generation", "credential")}
        c = self.c
        monitor = threading.Event()
        receipt = threading.Event()

        class Adapter(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                obj = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if obj["args"].get("keepalive"):
                    monitor.set()
                try:
                    data = c.invoke(obj["plugin"], obj["command"], obj["args"])
                    body = {"ok": True, "data": data}
                    if obj["command"] == "receipt":
                        receipt.set()
                except HarnessError:
                    body = {"ok": False, "error": {"code": "STALE_BINDING"}}
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(body).encode())

        with ThreadingHTTPServer(("127.0.0.1", 0), Adapter) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            plugin = Path(os.environ["DCS_REVIEWED_ADDONS"]) / "agent.claude"
            client = str(plugin / "scripts/client.py")
            (self.root / "runtime/v2").mkdir(parents=True)
            (self.root / "runtime/v2/server.json").write_text(
                json.dumps(
                    {"host": "127.0.0.1", "port": server.server_port, "key": "fixture"}
                )
            )
            (self.root / "bound.json").write_text(
                json.dumps({"session": "session-one", "auth": auth})
            )
            env = {
                "DCS_PAIR_DIR": str(self.root),
                "DCS_WORKSPACE": str(self.root),
                "DCS_AGENT_METHOD": "native_notification",
                "CLAUDE_CODE_SESSION_ID": "session-one",
                "PYTHONDONTWRITEBYTECODE": "1",
            }

            def hook(event):
                return subprocess.run(
                    [sys.executable, client, "hook"],
                    input=json.dumps(
                        {
                            "cwd": str(self.root),
                            "hook_event_name": event,
                            "session_id": "session-one",
                            "tool_input": {"command": "local test"},
                        }
                    ),
                    text=True,
                    check=True,
                    capture_output=True,
                    cwd=self.root,
                    env=env,
                    timeout=4,
                ).stdout

            proc = None
            try:
                hook("UserPromptSubmit")
                proc = subprocess.Popen(
                    [sys.executable, client, "native_notification"],
                    cwd=self.root,
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
                self.assertTrue(monitor.wait(3))
                self.assertEqual(self.c.snapshot()["attempts"], {"queued": 1})
                with ThreadPoolExecutor(2) as pool:
                    printed = list(pool.map(hook, ["PostToolUse", "PostToolBatch"]))
                self.assertEqual(sum(bool(p) for p in printed), 1)
                self.assertEqual(
                    sum("confirmed_at" in r for r in self.c.box.values()), 1
                )
                hook("PermissionRequest")
                self.d.emit()
                self.d.now += 1
                self.assertEqual(self.c.snapshot()["attempts"]["queued"], 1)
                hook("Stop")
                self.assertTrue(receipt.wait(3))
                self.c.revoke()
                stdout, _ = proc.communicate(timeout=3)
                self.assertEqual(stdout.count("[DCS] Inbox"), 1)
                self.assertEqual(
                    sum("confirmed_at" in r for r in self.c.box.values()), 2
                )
            finally:
                if proc is not None and proc.poll() is None:
                    proc.terminate()
                    proc.communicate(timeout=3)
                server.shutdown()
                thread.join(1)

    def test_matrix_before_handoff(self):
        for interrupt in [
            "mute",
            "pause",
            "disconnect",
            "takeover",
            "expire",
            "disable",
            "restart",
            "wait",
        ]:
            with self.subTest(interrupt=interrupt):
                self.d.control.mode = "observe"
                self.d.control.muted = False
                self.observations = 0
                self.calls.clear()
                self.reject = True
                self.prepare()

                def stop(interrupt=interrupt):
                    if interrupt == "mute":
                        self.d.control.muted = True
                        self.c.mute(True)
                    elif interrupt == "pause":
                        self.d.control.mode = "paused"
                        self.c.pause()
                    elif interrupt == "disconnect":
                        self.c.invoke("agent", "disconnect", self.auth)
                    elif interrupt == "expire":
                        self.d.now += 16
                    elif interrupt == "disable":
                        self.runtime.addons.records["agent.codex"]["enabled"] = False
                    elif interrupt == "restart":
                        self.c.close()
                    elif interrupt == "wait":
                        self.c.invoke("inbox", "wait", dict(self.scope, timeout_s=0))
                    else:
                        self.c.revoke()

                self.at_recheck = stop
                self.run_once()
                self.assertEqual([m for m, _ in self.submits()], ["turn/steer"])
                self.runtime.addons.records["agent.codex"]["enabled"] = True
                self.c.revoke()
                if self.c.closing:
                    self.c = self.d.c = self.runtime.connected = Connected(self.runtime)
                    self.c.clock = lambda: self.d.now
                    self.c.start()
                    self.addCleanup(self.c.close)

    def test_initial_state_and_policy_matrix(self):
        for initial, after, policy, methods in [
            ("idle", "idle", {}, ["turn/start"]),
            ("active", "active", {}, ["turn/steer"]),
            ("active", "idle", {"busy": "silent"}, []),
            ("active", "idle", {"idle": "silent"}, []),
            ("idle", "idle", {"idle": "silent"}, []),
            ("active", "idle", {}, ["turn/start"]),
        ]:
            with self.subTest(initial=initial, after=after, policy=policy):
                self.initial, self.after = initial, after
                self.observations = 0
                self.calls.clear()
                self.prepare(**policy)
                self.run_once()
                self.assertEqual([m for m, _ in self.submits()], methods)
                self.c.revoke()

    def test_two_bridges_pause_boundaries_and_unchanged_instances(self):
        self.connect()
        first = self.auth
        s = self.d.add("f10")
        self.install("agent.claude")
        self.connect("agent.claude", "second")
        self.d.add()
        self.d.control.mode = "paused"
        self.d.control.generation += 1
        self.assertEqual(self.c.pause(), self.c.pause())
        self.append()
        high = self.c.boundary()
        self.c.resume(high)
        self.d.control.mode = "observe"
        self.d.control.generation += 1
        self.assertEqual(len(self.c.bindings), 2)
        self.assertEqual(
            self.c.subs[s["subscription_id"]]["instance_id"], s["instance_id"]
        )
        self.assertEqual(
            self.c.bindings[first["binding_id"]]["generation"], first["generation"]
        )
        self.menu.poll_inputs_once()
        self.d.collect()
        self.assertFalse(self.c.box)
        self.append()
        self.menu.poll_inputs_once()
        self.d.collect()
        self.assertEqual([r["first_id"] for r in self.c.box.values()], [2])
        self.c.pause()
        self.d.now += 61
        self.c.boundary()
        self.assertEqual(len(self.c.resume()["reconnect"]), 2)

    def test_uncached_inputs_overflow_owners_and_ack_after_queue(self):
        self.d.add("f10", filter={"action": "invite"})
        for _ in range(260):
            self.append()
        self.menu.poll_inputs_once()
        self.d.collect()
        s = next(iter(self.c.subs.values()))
        self.assertEqual((s["gap"], s["gap_through"], s["cursor"]), (True, 4, 260))
        self.assertEqual(len(self.c.box), 256)
        self.menu.acknowledge(["42:5"])
        self.assertEqual(
            self.c.invoke("inbox", "claim", dict(self.d.scope, limit=1))["deliveries"][
                0
            ]["first_id"],
            6,
        )
        self.assertEqual(
            next(iter(self.c.box.values()))["source_reason"], "acknowledged"
        )
