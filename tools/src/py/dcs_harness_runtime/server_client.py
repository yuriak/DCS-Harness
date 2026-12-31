"""Loopback HTTP client for the resident DCS-Harness server."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


LOCAL = build_opener(ProxyHandler({}), NoRedirect())

from .result import ErrorCode, HarnessError, ResultEnvelope


SERVER_API_VERSION = 2
LOOPBACK_HOST = "127.0.0.1"
AUTO_READY_ATTEMPTS = 3
AUTO_READY_INTERVAL_SECONDS = 0.1
DEFAULT_INVOKE_TIMEOUT_SECONDS = 305.0


@dataclass(frozen=True)
class ServerState:
    pid: int
    host: str
    port: int
    started_at: str
    api_version: int
    key: str = ""

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "ServerState":
        try:
            state = cls(
                pid=int(value["pid"]),
                host=str(value["host"]),
                port=int(value["port"]),
                started_at=str(value["started_at"]),
                api_version=int(value["api_version"]),
                key=str(value.get("key", "")),
            )
        except (KeyError, TypeError, ValueError) as error:
            raise HarnessError(
                ErrorCode.SERVER_UNAVAILABLE,
                "Resident server state is invalid.",
            ) from error
        if state.host != LOOPBACK_HOST or not (1 <= state.port <= 65535):
            raise HarnessError(
                ErrorCode.SERVER_UNAVAILABLE,
                "Resident server state does not identify an allowed loopback endpoint.",
            )
        if state.api_version != SERVER_API_VERSION:
            raise HarnessError(
                ErrorCode.SERVER_UNAVAILABLE,
                "Resident server API version is incompatible.",
                details={
                    "server_api_version": state.api_version,
                    "supported_api_version": SERVER_API_VERSION,
                },
            )
        return state


class ServerClient:
    def __init__(
        self,
        repository_root: Path,
        *,
        timeout: float = 0.25,
        invoke_timeout: float = DEFAULT_INVOKE_TIMEOUT_SECONDS,
    ) -> None:
        self.state_path = repository_root.resolve() / "runtime" / "v2" / "server.json"
        # Health probes must stay short so auto backend selection remains bounded.
        self.timeout = timeout
        # Plugin calls may legitimately run up to the public 300-second gRPC limit.
        self.invoke_timeout = invoke_timeout

    def load_state(self) -> ServerState:
        try:
            value = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise HarnessError(
                ErrorCode.SERVER_UNAVAILABLE,
                "Resident server state is unavailable.",
                details={"state_path": str(self.state_path)},
            ) from error
        if not isinstance(value, dict):
            raise HarnessError(
                ErrorCode.SERVER_UNAVAILABLE,
                "Resident server state must be a JSON object.",
            )
        return ServerState.from_dict(value)

    @staticmethod
    def _url(state: ServerState, path: str) -> str:
        return f"http://{state.host}:{state.port}{path}"

    def _request(
        self,
        state: ServerState,
        path: str,
        *,
        payload: Mapping[str, Any] | None = None,
        timeout: float,
    ) -> Any:
        data = None
        headers = {"Accept": "application/json"}
        method = "GET"
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["X-Harness-Key"] = state.key
            headers["Content-Type"] = "application/json"
            method = "POST"
        request = Request(
            self._url(state, path), data=data, headers=headers, method=method
        )
        try:
            with LOCAL.open(request, timeout=timeout) as response:
                body = response.read()
        except (HTTPError, URLError, OSError, TimeoutError) as error:
            raise HarnessError(
                ErrorCode.SERVER_UNAVAILABLE,
                "Resident server is unreachable.",
                details={"exception_type": type(error).__name__},
            ) from error
        try:
            value = json.loads(body)
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise HarnessError(
                ErrorCode.SERVER_UNAVAILABLE,
                "Resident server returned invalid JSON.",
            ) from error
        return value

    def health(self, state: ServerState | None = None) -> ServerState:
        state = state or self.load_state()
        value = self._request(state, "/health", timeout=self.timeout)
        if not isinstance(value, dict) or not value.get("ok"):
            raise HarnessError(
                ErrorCode.SERVER_UNAVAILABLE,
                "Resident server health check failed.",
            )
        if value.get("product_version") != "2.1.0rc1":
            raise HarnessError(
                ErrorCode.SERVER_UNAVAILABLE,
                "Resident build differs. Use its original CLI for takeover and shutdown before migration.",
                details={
                    "server_api_version": state.api_version,
                    "product_version": value.get("product_version", "legacy"),
                },
            )
        try:
            matches_state = (
                int(value["api_version"]) == state.api_version
                and int(value["pid"]) == state.pid
                and str(value["host"]) == state.host
                and int(value["port"]) == state.port
            )
        except (KeyError, TypeError, ValueError):
            matches_state = False
        if not matches_state:
            raise HarnessError(
                ErrorCode.SERVER_UNAVAILABLE,
                "Resident server health response does not match its state file.",
            )
        return state

    def wait_until_ready(
        self,
        *,
        attempts: int = AUTO_READY_ATTEMPTS,
        interval: float = AUTO_READY_INTERVAL_SECONDS,
    ) -> ServerState:
        """Validate a published server state with a short startup grace period."""
        state = self.load_state()
        last_error: HarnessError | None = None
        for attempt in range(attempts):
            try:
                return self.health(state)
            except HarnessError as error:
                if error.code is not ErrorCode.SERVER_UNAVAILABLE:
                    raise
                last_error = error
                if attempt + 1 < attempts:
                    time.sleep(interval)
        assert last_error is not None
        raise last_error

    def ensure_started(self, root):
        import sys, subprocess, os
        from .local_lock import acquire

        lock = None
        try:
            try:
                lock = acquire(root, "startup.lock")
            except HarnessError:
                pass
            if lock:
                try:
                    return self.health()
                except HarnessError as e:
                    if (e.details or {}).get("server_api_version"):
                        raise
                options = (
                    {
                        "creationflags": subprocess.CREATE_NEW_PROCESS_GROUP
                        | subprocess.DETACHED_PROCESS
                    }
                    if os.name == "nt"
                    else {"start_new_session": True}
                )
                with (self.state_path.parent / "startup.log").open("ab") as log:
                    subprocess.Popen(
                        [
                            sys.executable,
                            str(root / "tools/src/py/dcs_harness.py"),
                            "--port",
                            "0",
                            "serve",
                        ],
                        cwd=root,
                        stdin=subprocess.DEVNULL,
                        stdout=log,
                        stderr=log,
                        **options,
                    )
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                try:
                    return self.health()
                except HarnessError as e:
                    if (e.details or {}).get("server_api_version"):
                        raise
                time.sleep(0.1)
            raise HarnessError(
                ErrorCode.SERVER_UNAVAILABLE,
                "Startup timed out. Inspect runtime/v2/startup.log.",
            )
        finally:
            if lock:
                lock.close()

    def invoke(
        self,
        plugin: str,
        command: str,
        args: Mapping[str, Any],
        *,
        request_id: str,
        state: ServerState | None = None,
    ) -> ResultEnvelope:
        state = self.health(state)
        try:
            value = self._request(
                state,
                "/invoke",
                payload={
                    "plugin": plugin,
                    "command": command,
                    "args": dict(args),
                    "request_id": request_id,
                },
                timeout=self.invoke_timeout,
            )
            return ResultEnvelope.from_dict(value)
        except (HarnessError, KeyError, ValueError, TypeError, AttributeError) as exc:
            raise HarnessError(
                ErrorCode.EFFECT_UNKNOWN,
                "Reply unavailable after submission. Inspect control history before acting.",
                details={
                    "sent": "unknown",
                    "retry_safe": False,
                    "operation_id": (args.get("guard") or {}).get("operation_id"),
                },
            ) from exc
