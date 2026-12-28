"""A16. Synthetic loopback only. No browser, game or external connection."""

import http.client
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools/src/py"))
from dcs_harness_runtime.server import CapabilityServer


class PanelCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.server = CapabilityServer(Path(tmp.name), port=0, autostart_plugins=())
        t = threading.Thread(target=self.server.serve_forever)
        t.start()
        self.addCleanup(t.join, 2)
        self.addCleanup(self.server.shutdown)
        self.rt = self.server.httpd.runtime

    def send(self, path, body=None, **headers):
        connection = http.client.HTTPConnection(
            self.server.host, self.server.port, timeout=2
        )
        try:
            connection.request(
                "GET" if body is None else "POST",
                path,
                None if body is None else json.dumps(body),
                headers,
            )
            response = connection.getresponse()
            return response.status, response.read()
        finally:
            connection.close()

    def test_same_origin_scoped_takeover(self):
        self.assertEqual(self.send("/ui/")[0], 403)
        self.rt.ui.command("start")
        h = {
            "Content-Type": "application/json",
            "Origin": self.rt.ui.origin,
            "X-Panel": self.rt.ui.token,
        }
        self.assertEqual(self.send("/ui/", Host="foreign.test")[0], 403)
        self.assertEqual(
            self.send(
                "/ui/action",
                {"action": "stop"},
                **{**h, "Origin": "https://foreign.test"},
            )[0],
            403,
        )
        self.assertEqual(
            self.send("/invoke", {"plugin": "lua", "command": "eval"}, **h)[0], 403
        )
        self.assertEqual(self.send("/ui/action", {"action": "eval"}, **h)[0], 403)
        status, raw = self.send("/ui/action", {"action": "takeover"}, **h)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)["data"]["mode"], "takeover")
        self.assertEqual(self.send("/ui/action", {"action": "resume"}, **h)[0], 403)
        state = json.loads(self.send("/ui/state", **h)[1])
        self.assertEqual(state["api"], 2)
        self.assertNotIn(self.server.httpd.key, json.dumps(state))
        self.assertEqual(
            json.loads(self.send("/ui/state?cursor=" + state["cursor"], **h)[1])[
                "delta"
            ],
            {},
        )
        self.rt.ui.command("stop")
        self.assertEqual(self.send("/ui/state", **h)[0], 403)
        self.assertEqual(self.send("/health")[0], 200)

    def test_expired_tab_rejected_after_reopening(self):
        self.rt.ui.command("start")
        old = {
            "X-Panel": self.rt.ui.token,
            "Origin": self.rt.ui.origin,
            "Content-Type": "application/json",
        }
        self.rt.ui.command("start")
        self.assertEqual(self.send("/ui/action", {"action": "takeover"}, **old)[0], 403)
        self.assertEqual(self.rt.control.mode, "observe")
        self.assertEqual(self.send("/ui/state", **old)[0], 403)
