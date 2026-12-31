"""Public Python API for a local checkout or unpacked product. Standard library only."""

import json
import subprocess
import sys
import time
import uuid
from pathlib import Path

IDENTITY = ("workspace_id", "resident_instance_id", "session_epoch", "generation")


class Failure(RuntimeError):
    """An invocation failed. A transport failure never implies safe replay."""

    def __init__(self, response):
        self.response = response
        self.code = response["error"]["code"]
        super().__init__(self.code + " " + response["error"]["message"])


class Client:
    def __init__(self, root, *, python=sys.executable, backend="auto", timeout=310):
        self.root = Path(root).resolve(strict=True)
        self.command = [
            str(python),
            str(self.root / "tools/src/py/dcs_harness.py"),
            "--backend",
            backend,
            "--args-json",
            "-",
        ]
        self.timeout = timeout

    def request(self, plugin, operation, **args):
        raw = json.dumps(args, ensure_ascii=False, allow_nan=False).encode()
        try:
            proc = subprocess.run(
                [*self.command, plugin, operation],
                input=raw,
                cwd=self.root,
                capture_output=True,
                timeout=self.timeout,
                check=False,
            )
            result = json.loads(proc.stdout)
            if not isinstance(result, dict) or "ok" not in result:
                raise ValueError
            return result
        except (ValueError, subprocess.TimeoutExpired, OSError) as exc:
            raise Failure(
                {
                    "ok": False,
                    "error": {
                        "code": "EFFECT_UNKNOWN",
                        "message": "No response. Inspect control history before retrying.",
                    },
                }
            ) from exc

    def call(self, plugin, operation, **args):
        result = self.request(plugin, operation, **args)
        if not result["ok"]:
            raise Failure(result)
        return result["data"]

    def find(self, query):
        return self.call("capabilities", "find", query=query)["matches"]

    def watch(self, **args):
        return self.call("watch", "wait", **args)

    def grant(self, reviewed):
        """Only call after player approval of this exact attachment."""
        return self.call("control", "resume", **{k: reviewed[k] for k in IDENTITY})

    @staticmethod
    def guard(active, *, ttl=10, unit=None, unit_id=None):
        if active.get("mode") != "active" or not 0 < ttl <= 300:
            raise ValueError("Use a current grant and bounded TTL.")
        return dict(
            {k: active[k] for k in IDENTITY},
            unit=unit,
            unit_id=unit_id,
            operation_id=uuid.uuid4().hex,
            expires_at=time.time() + ttl,
            ttl_ms=ttl * 1000,
        )
