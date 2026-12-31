#!/usr/bin/env python3
"""Thin command-line frontend for the DCS-Harness capability runtime."""

from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from pathlib import Path
from typing import Any, Sequence


def discover_repository_root() -> Path:
    current = Path(__file__).resolve().parent
    for candidate in (current, *current.parents):
        if (candidate / ".gitmodules").is_file() or (
            candidate / "distribution.json"
        ).is_file():
            return candidate
    return Path(__file__).resolve().parents[3]


def _runtime_python(repository_root: Path) -> Path:
    if sys.platform == "win32":
        return repository_root / "runtime" / "v2" / "venv" / "Scripts" / "python.exe"
    return repository_root / "runtime" / "v2" / "venv" / "bin" / "python"


def _running_in_runtime_venv(target: Path, prefix: str | Path | None = None) -> bool:
    venv_root = target.parent.parent
    try:
        return Path(prefix or sys.prefix).resolve() == venv_root.resolve()
    except OSError:
        return False


def _ensure_runtime_python(repository_root: Path) -> None:
    target = _runtime_python(repository_root)
    if not target.is_file() or os.environ.get("DCS_HARNESS_RUNTIME_PYTHON") == "1":
        return
    if _running_in_runtime_venv(target):
        return
    environment = os.environ.copy()
    environment["DCS_HARNESS_RUNTIME_PYTHON"] = "1"
    if sys.platform == "win32":
        import subprocess

        raise SystemExit(
            subprocess.call(
                [str(target), str(Path(__file__).resolve()), *sys.argv[1:]],
                env=environment,
            )
        )
    os.execve(
        str(target),
        [str(target), str(Path(__file__).resolve()), *sys.argv[1:]],
        environment,
    )


class CanonicalArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        from dcs_harness_runtime.result import ErrorCode, HarnessError

        raise HarnessError(ErrorCode.INVALID_ARGUMENT, message)


def parse_request(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = CanonicalArgumentParser(
        description="DCS-Harness 2.1 | find TEXT, doctor, capabilities, describe NAME, addons, examples, mission, debrief, session, events, agent, subscriptions, inbox, control, ui, serve. Use --args-json - for private stdin."
    )
    parser.add_argument(
        "--backend",
        choices=("auto", "direct", "server"),
        default="auto",
        help="Invocation backend (default: auto).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=7777,
        help="Loopback port for the serve command (default: 7777).",
    )
    parser.add_argument(
        "--args-json",
        default="{}",
        help="JSON object merged with trailing positional plugin arguments.",
    )
    parser.add_argument("plugin", nargs="?", help="Target plugin name, or serve.")
    parser.add_argument("command", nargs="?", help="Target plugin command.")
    parser.add_argument("plugin_args", nargs="*", help="Plugin positional arguments.")
    return parser.parse_args(argv)


def _parse_plugin_args(namespace: argparse.Namespace) -> dict[str, Any]:
    from dcs_harness_runtime.result import ErrorCode, HarnessError

    try:
        raw = namespace.args_json
        if raw == "-":
            raw = sys.stdin.read(1048577)
        elif raw.startswith("@"):
            with Path(raw[1:]).open(encoding="utf-8-sig") as file:
                raw = file.read(1048577)
        if len(raw) > 1048576:
            raise HarnessError(
                ErrorCode.INVALID_ARGUMENT, "Arguments exceed 1 MiB characters."
            )
        value = json.loads(raw)
    except (OSError, UnicodeError) as exc:
        raise HarnessError(
            ErrorCode.INVALID_ARGUMENT, "Cannot read arguments as UTF-8."
        ) from exc
    except json.JSONDecodeError as error:
        raise HarnessError(
            ErrorCode.INVALID_ARGUMENT,
            "--args-json must contain valid JSON.",
            details={"line": error.lineno, "column": error.colno},
        ) from error
    if not isinstance(value, dict):
        raise HarnessError(
            ErrorCode.INVALID_ARGUMENT,
            "--args-json must contain a JSON object.",
        )
    if namespace.plugin_args:
        value["_"] = list(namespace.plugin_args)
    return value


def _normalize_target(
    plugin: str, command: str, plugin_args: Sequence[str]
) -> tuple[str, str]:
    if plugin == "status" and not command and not plugin_args:
        return "plugins", "status"
    if not command and plugin in ("doctor", "capabilities", "ui"):
        return plugin, {"doctor": "status", "capabilities": "list", "ui": "start"}[
            plugin
        ]
    return plugin, command


def invoke_request(
    repository_root: Path,
    *,
    backend: str,
    plugin: str,
    command: str,
    args: dict[str, Any],
    request_id: str,
):
    from dcs_harness_runtime.resident import CapabilityRuntime
    from dcs_harness_runtime.result import ErrorCode, HarnessError
    from dcs_harness_runtime.server_client import ServerClient

    def dispatch_direct():
        with CapabilityRuntime(repository_root, mode="direct") as runtime:
            return runtime.dispatch(plugin, command, args, request_id=request_id)

    from dcs_harness_runtime.routes import direct

    safe = direct(plugin, command)
    if backend == "direct" and not safe:
        raise HarnessError(
            ErrorCode.CAPABILITY_UNAVAILABLE, "Use the resident for this operation."
        )
    if backend == "direct":
        return dispatch_direct()

    client = ServerClient(repository_root)
    if backend == "server":
        return client.invoke(plugin, command, args, request_id=request_id)

    try:
        state = client.wait_until_ready()
    except HarnessError as error:
        if error.code is not ErrorCode.SERVER_UNAVAILABLE or (error.details or {}).get(
            "server_api_version"
        ):
            raise
        if safe:
            return dispatch_direct()
        state = client.ensure_started(repository_root)
    return client.invoke(plugin, command, args, request_id=request_id, state=state)


def main(argv: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stdin):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf8")
    repository_root = discover_repository_root()
    _ensure_runtime_python(repository_root)

    from dcs_harness_runtime.result import ErrorCode, HarnessError, ResultEnvelope

    request_id = uuid.uuid4().hex
    plugin = ""
    command = ""
    try:
        namespace = parse_request(argv)
        plugin = namespace.plugin or ""
        command = namespace.command or ""
        if plugin == "serve" and not command and not namespace.plugin_args:
            from dcs_harness_runtime.server import run_server

            return run_server(repository_root, port=namespace.port)
        plugin, command = _normalize_target(plugin, command, namespace.plugin_args)
        if plugin == "find":
            namespace.plugin_args = (
                [command] if command else []
            ) + namespace.plugin_args
            plugin, command = "capabilities", "find"
        if not plugin or not command:
            raise HarnessError(
                ErrorCode.INVALID_ARGUMENT,
                "A plugin name and command are required.",
            )
        plugin_args = _parse_plugin_args(namespace)
        if plugin == "describe" and command != "show":
            plugin_args["name"] = command
            command = "show"
        if (
            plugin == "agent"
            and command in ("pair", "connect")
            and namespace.args_json != "-"
        ):
            raise HarnessError(
                ErrorCode.INVALID_ARGUMENT,
                "Send private pairing data via --args-json -",
            )
        result = invoke_request(
            repository_root,
            backend=namespace.backend,
            plugin=plugin,
            command=command,
            args=plugin_args,
            request_id=request_id,
        )
        result.meta["backend_requested"] = namespace.backend
    except HarnessError as error:
        result = ResultEnvelope.failure(
            request_id=request_id,
            plugin=plugin,
            command=command,
            error=error,
            meta={
                "backend": (namespace.backend if "namespace" in locals() else "none"),
                "backend_requested": (
                    namespace.backend if "namespace" in locals() else None
                ),
                "duration_ms": 0.0,
            },
        )
    except Exception as error:
        result = ResultEnvelope.failure(
            request_id=request_id,
            plugin=plugin,
            command=command,
            error=HarnessError(
                ErrorCode.INTERNAL_ERROR,
                "CLI invocation failed unexpectedly.",
                details={"exception_type": type(error).__name__},
            ),
            meta={"backend": "none", "duration_ms": 0.0},
        )

    print(result.to_json())
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
