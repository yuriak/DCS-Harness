from __future__ import annotations

import json
import io
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
SETUP_SOURCE = REPOSITORY_ROOT / "tools" / "src" / "py"
sys.path.insert(0, str(SETUP_SOURCE))

from dcs_harness import _normalize_target, _running_in_runtime_venv, main  # noqa: E402
from dcs_harness_runtime.plugin_api import PluginResolver, PluginSource  # noqa: E402
from dcs_harness_runtime.resident import CapabilityRuntime  # noqa: E402
from dcs_harness_runtime.result import ErrorCode, HarnessError  # noqa: E402
from dcs_harness_runtime.result import ResultEnvelope  # noqa: E402


VALID_PLUGIN = """\
PLUGIN_NAME = {name!r}
PLUGIN_API_VERSION = 1

def describe():
    return {{"name": PLUGIN_NAME, "api_version": PLUGIN_API_VERSION, "commands": {{"ping": {{}}}}}}

def invoke(context, command, args):
    if command != "ping":
        from dcs_harness_runtime.result import ErrorCode, HarnessError
        raise HarnessError(ErrorCode.COMMAND_NOT_FOUND, f"Unknown command: {{command}}")
    return {{"pong": True, "args": dict(args)}}
"""


class RuntimeRepository:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.builtin = root / "tools" / "src" / "py" / "plugins"
        self.runtime = root / "runtime" / "v2" / "plugins" / "py"
        self.builtin.mkdir(parents=True)
        self.runtime.mkdir(parents=True)
        (root / ".gitmodules").touch()

    def write_builtin(self, name: str, content: str | None = None) -> Path:
        path = self.builtin / f"{name}.py"
        path.write_text(content or VALID_PLUGIN.format(name=name), encoding="utf-8")
        return path

    def write_runtime(self, name: str, content: str | None = None) -> Path:
        path = self.runtime / f"{name}.py"
        path.write_text(content or VALID_PLUGIN.format(name=name), encoding="utf-8")
        return path


class PluginResolutionTests(unittest.TestCase):
    def test_builtin_resolution(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            repository = RuntimeRepository(Path(temporary))
            target = repository.write_builtin("alpha")
            spec = PluginResolver(repository.root).resolve("alpha")
        self.assertEqual(spec.source, PluginSource.BUILTIN)
        self.assertEqual(spec.path, target)

    def test_runtime_resolution(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            repository = RuntimeRepository(Path(temporary))
            target = repository.write_runtime("alpha")
            spec = PluginResolver(repository.root).resolve("alpha")
        self.assertEqual(spec.source, PluginSource.RUNTIME)
        self.assertEqual(spec.path, target)

    def test_missing_plugin(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            repository = RuntimeRepository(Path(temporary))
            with self.assertRaises(HarnessError) as raised:
                PluginResolver(repository.root).resolve("missing")
        self.assertEqual(raised.exception.code, ErrorCode.PLUGIN_NOT_FOUND)

    def test_builtin_runtime_conflict(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            repository = RuntimeRepository(Path(temporary))
            repository.write_builtin("alpha")
            repository.write_runtime("alpha")
            with self.assertRaises(HarnessError) as raised:
                PluginResolver(repository.root).resolve("alpha")
        self.assertEqual(raised.exception.code, ErrorCode.PLUGIN_NAME_CONFLICT)

    def test_invalid_name_rejects_path_traversal(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            repository = RuntimeRepository(Path(temporary))
            with self.assertRaises(HarnessError) as raised:
                PluginResolver(repository.root).resolve("../alpha")
        self.assertEqual(raised.exception.code, ErrorCode.INVALID_ARGUMENT)


class LazyLoadingTests(unittest.TestCase):
    def test_discovery_does_not_import_plugins(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            repository = RuntimeRepository(Path(temporary))
            marker = repository.root / "imported"
            side_effect = (
                f"from pathlib import Path\nPath({str(marker)!r}).write_text('imported')\n"
                + VALID_PLUGIN.format(name="sleeping")
            )
            repository.write_runtime("sleeping", side_effect)

            discovered = PluginResolver(repository.root).discover()

            self.assertEqual(discovered["runtime"], ["sleeping"])
            self.assertFalse(marker.exists())

    def test_dispatch_imports_only_target_plugin(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            repository = RuntimeRepository(Path(temporary))
            marker = repository.root / "beta-imported"
            repository.write_builtin("alpha")
            beta = (
                f"from pathlib import Path\nPath({str(marker)!r}).write_text('imported')\n"
                + VALID_PLUGIN.format(name="beta")
            )
            repository.write_runtime("beta", beta)

            with CapabilityRuntime(repository.root, mode="direct") as runtime:
                result = runtime.dispatch("alpha", "ping")

            self.assertTrue(result.ok)
            self.assertFalse(marker.exists())

    def test_dispatch_ignores_one_hundred_unrelated_plugins(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            repository = RuntimeRepository(Path(temporary))
            repository.write_builtin("target")
            for index in range(100):
                name = f"dummy_{index}"
                repository.write_runtime(
                    name,
                    "raise RuntimeError('unrelated plugin was eagerly imported')\n",
                )

            with CapabilityRuntime(repository.root, mode="direct") as runtime:
                result = runtime.dispatch("target", "ping")

            self.assertTrue(result.ok)


class PluginContractTests(unittest.TestCase):
    def _load_error(self, content: str) -> HarnessError:
        with tempfile.TemporaryDirectory() as temporary:
            repository = RuntimeRepository(Path(temporary))
            repository.write_runtime("broken", content)
            resolver = PluginResolver(repository.root)
            with self.assertRaises(HarnessError) as raised:
                resolver.load(resolver.resolve("broken"))
        return raised.exception

    def test_missing_name(self) -> None:
        error = self._load_error("PLUGIN_API_VERSION = 1\ndef invoke(c, x, a): return {}\n")
        self.assertEqual(error.code, ErrorCode.PLUGIN_API_INCOMPATIBLE)

    def test_wrong_api_version(self) -> None:
        error = self._load_error(
            "PLUGIN_NAME = 'broken'\nPLUGIN_API_VERSION = 2\ndef invoke(c, x, a): return {}\n"
        )
        self.assertEqual(error.code, ErrorCode.PLUGIN_API_INCOMPATIBLE)

    def test_missing_invoke(self) -> None:
        error = self._load_error("PLUGIN_NAME = 'broken'\nPLUGIN_API_VERSION = 1\n")
        self.assertEqual(error.code, ErrorCode.PLUGIN_API_INCOMPATIBLE)

    def test_invalid_runtime_kind(self) -> None:
        error = self._load_error(
            "PLUGIN_NAME = 'broken'\nPLUGIN_API_VERSION = 1\n"
            "PLUGIN_RUNTIME = 'daemon'\n"
            "def invoke(c, x, a): return {}\n"
        )
        self.assertEqual(error.code, ErrorCode.PLUGIN_API_INCOMPATIBLE)

    def test_stateless_plugin_cannot_declare_lifecycle_hook(self) -> None:
        error = self._load_error(
            "PLUGIN_NAME = 'broken'\nPLUGIN_API_VERSION = 1\n"
            "def start(c, r): pass\n"
            "def invoke(c, x, a): return {}\n"
        )
        self.assertEqual(error.code, ErrorCode.PLUGIN_API_INCOMPATIBLE)

    def test_describe_target(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            repository = RuntimeRepository(Path(temporary))
            repository.write_runtime("alpha")
            resolver = PluginResolver(repository.root)
            metadata = resolver.describe(resolver.resolve("alpha"))
        self.assertEqual(metadata["name"], "alpha")
        self.assertEqual(metadata["source"], "runtime")

    def test_optional_fast_report_is_discoverable(self) -> None:
        content = VALID_PLUGIN.format(name="alpha") + "\ndef fast_report(c, r): return {'health': 'ready'}\n"
        with tempfile.TemporaryDirectory() as temporary:
            repository = RuntimeRepository(Path(temporary))
            repository.write_runtime("alpha", content)
            resolver = PluginResolver(repository.root)
            loaded = resolver.load(resolver.resolve("alpha"))
            metadata = resolver.describe_loaded(loaded)
        self.assertTrue(metadata["has_fast_report"])

    def test_non_callable_fast_report_is_rejected(self) -> None:
        error = self._load_error(
            "PLUGIN_NAME = 'broken'\nPLUGIN_API_VERSION = 1\n"
            "fast_report = {}\n"
            "def invoke(c, x, a): return {}\n"
        )
        self.assertEqual(error.code, ErrorCode.PLUGIN_API_INCOMPATIBLE)


class DispatcherTests(unittest.TestCase):
    def test_success_envelope_and_lifecycle_without_payload(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            repository = RuntimeRepository(Path(temporary))
            repository.write_builtin("alpha")
            with CapabilityRuntime(repository.root, mode="direct") as runtime:
                result = runtime.dispatch(
                    "alpha", "ping", {"secret_payload": "not-for-log"}
                )

            self.assertTrue(result.ok)
            self.assertEqual(result.meta["plugin_source"], "builtin")
            record_text = (
                repository.root / "runtime" / "v2" / "logs" / "calls.jsonl"
            ).read_text(encoding="utf-8")
            record = json.loads(record_text)
            self.assertEqual(record["plugin"], "alpha")
            self.assertNotIn("not-for-log", record_text)

    def test_structured_command_error(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            repository = RuntimeRepository(Path(temporary))
            repository.write_builtin("alpha")
            with CapabilityRuntime(repository.root, mode="direct") as runtime:
                result = runtime.dispatch("alpha", "unknown")
        self.assertFalse(result.ok)
        self.assertEqual(result.error.code, ErrorCode.COMMAND_NOT_FOUND.value)

    def test_non_serializable_plugin_result_is_structured_error(self) -> None:
        content = """\
PLUGIN_NAME = "broken"
PLUGIN_API_VERSION = 1
def invoke(context, command, args):
    return {object()}
"""
        with tempfile.TemporaryDirectory() as temporary:
            repository = RuntimeRepository(Path(temporary))
            repository.write_runtime("broken", content)
            with CapabilityRuntime(repository.root, mode="direct") as runtime:
                result = runtime.dispatch("broken", "anything")
        self.assertFalse(result.ok)
        self.assertEqual(result.error.code, ErrorCode.INTERNAL_ERROR.value)


class CliTests(unittest.TestCase):
    def run_cli(self, *arguments: str) -> tuple[subprocess.CompletedProcess[str], dict]:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        (root / ".gitmodules").touch()
        source = root / "tools/src/py"
        shutil.copytree(SETUP_SOURCE, source, ignore=shutil.ignore_patterns("__pycache__"))
        completed = subprocess.run(
            [
                sys.executable,
                str(source / "dcs_harness.py"),
                *arguments,
            ],
            cwd=root,
            check=False,
            capture_output=True,
            text=True,
        )
        lines = completed.stdout.splitlines()
        self.assertEqual(len(lines), 1, completed.stdout)
        return completed, json.loads(lines[0])

    def test_stdout_is_one_canonical_json_document(self) -> None:
        completed, payload = self.run_cli("--backend", "direct", "plugins", "list")
        self.assertEqual(completed.returncode, 0)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["meta"]["backend"], "direct")

    def test_invalid_json_argument(self) -> None:
        completed, payload = self.run_cli(
            "--args-json", "[", "plugins", "list"
        )
        self.assertEqual(completed.returncode, 1)
        self.assertEqual(payload["error"]["code"], "INVALID_ARGUMENT")

    def test_explicit_server_is_structured_unavailable(self) -> None:
        completed, payload = self.run_cli(
            "--backend", "server", "plugins", "list"
        )
        self.assertEqual(completed.returncode, 1)
        self.assertEqual(payload["error"]["code"], "SERVER_UNAVAILABLE")

    def test_auto_currently_dispatches_direct(self) -> None:
        completed, payload = self.run_cli("plugins", "list")
        self.assertEqual(completed.returncode, 0)
        self.assertEqual(payload["meta"]["backend"], "direct")
        self.assertEqual(payload["meta"]["backend_requested"], "auto")

    def test_runtime_venv_detection_uses_prefix_not_resolved_executable(self) -> None:
        runtime_python = REPOSITORY_ROOT / "runtime" / "v2" / "venv" / "bin" / "python"
        self.assertTrue(
            _running_in_runtime_venv(
                runtime_python,
                REPOSITORY_ROOT / "runtime" / "v2" / "venv",
            )
        )
        self.assertFalse(
            _running_in_runtime_venv(runtime_python, REPOSITORY_ROOT / "not-the-venv")
        )

    def test_status_shorthand_targets_plugins_status(self) -> None:
        self.assertEqual(_normalize_target("status", "", []), ("plugins", "status"))
        self.assertEqual(
            _normalize_target("status", "unexpected", []),
            ("status", "unexpected"),
        )

    @patch("dcs_harness.invoke_request")
    def test_status_shorthand_emits_canonical_json(self, invoke) -> None:
        invoke.return_value = ResultEnvelope.success(
            request_id="request",
            plugin="plugins",
            command="status",
            data={"health": "ready"},
            meta={"backend": "direct", "duration_ms": 1.0},
        )
        output = io.StringIO()
        with redirect_stdout(output):
            return_code = main(["--backend", "direct", "status"])
        payload = json.loads(output.getvalue())
        self.assertEqual(return_code, 0)
        self.assertEqual(payload["plugin"], "plugins")
        self.assertEqual(payload["command"], "status")
        self.assertEqual(payload["data"]["health"], "ready")
        self.assertEqual(invoke.call_args.kwargs["plugin"], "plugins")
        self.assertEqual(invoke.call_args.kwargs["command"], "status")


if __name__ == "__main__":
    unittest.main()
