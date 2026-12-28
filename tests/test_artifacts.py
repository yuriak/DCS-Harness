"""Offline A05–A07/A18 checks, entirely synthetic input."""

import importlib.util
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/src/py"))
from dcs_harness_runtime.artifacts import invoke, publish
from dcs_harness_runtime.result import HarnessError


class Handoff(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.runtime = SimpleNamespace(mode="direct", repository_root=ROOT)
        self.base = self.sample("original")

    def sample(
        self,
        name,
        *,
        temp=20,
        aircraft="Su-27",
        fuel="1200",
        trigger="start",
        extra="",
        script=True,
        version=20,
        option="true",
    ):
        path = self.root / (name + ".miz")
        with zipfile.ZipFile(path, "x") as z:
            z.writestr(
                "mission",
                'mission={version=%d, weather={season={temperature=%d}},units={[1]={unitId=9, type="%s",fuel=%s}},trig={actions={[1]="%s"}},%s}'
                % (version, temp, aircraft, fuel, trigger, extra),
            )
            z.writestr("options", "options={difficulty={labels=" + option + "}}")
            z.writestr("warehouses", "warehouses={}")
            z.writestr("l10n/DEFAULT/dictionary", "dictionary={}")
            z.writestr("l10n/DEFAULT/mapResource", 'mapResource={a="startup.lua"}')
            if script:
                z.writestr("l10n/DEFAULT/startup.lua", "-- data only")
        return path

    def check(self, path, command="diff", **args):
        return invoke(
            self.runtime,
            "mission",
            command,
            {"path": str(path), "base": str(self.base), "readback": False, **args},
        )

    def test_only_temperature(self):
        before = self.base.read_bytes()
        new = self.sample("variant", temp=13)
        field = "/mission/weather/season/temperature"
        report = self.check(new, allow=[field], expect={field: 13})
        self.assertEqual(report["checks"]["contract"], "pass")
        self.assertEqual(report["checks"]["live"], "skipped")
        self.assertEqual(report["differences"][0]["new"], 13)
        self.assertEqual(before, self.base.read_bytes())
        self.assertEqual(
            self.check(new, allow=["/mission/weather"])["checks"]["contract"], "fail"
        )

    def test_waiver_is_exact_and_stale_after_edit(self):
        path = self.sample("me", aircraft="J-11A", trigger="changed")
        report = self.check(path, allow=[])
        changes = report["differences"]
        self.assertEqual(len(changes), 2)
        aircraft = next(d for d in changes if d["path"].endswith("/type"))
        self.assertEqual(aircraft["identity"], "unitId=9")
        approved = self.check(
            path,
            "accept",
            change_id=aircraft["change_id"],
            reason="Pilot accepted one slot",
            parent_digest=report["parent_digest"],
            output_digest=report["output_digest"],
        )
        self.assertEqual(len(approved["unexpected"]), 1)
        history = self.root / approved["sidecar"]
        self.assertEqual(
            self.check(path, "verify", history=history)["unexpected"],
            approved["unexpected"],
        )
        with self.assertRaises(HarnessError):
            self.check(
                self.sample("later", aircraft="J-11A"), "verify", history=history
            )

    def test_unknown_fields_options_strings_and_members_survive(self):
        path = self.sample(
            "me",
            version=22,
            option="false",
            fuel='"1200"',
            extra="unknown={name=35,value=true}",
            script=False,
        )
        report = self.check(path)
        self.assertEqual(report["checks"]["archive"], "fail")
        self.assertTrue(report["missing"])
        self.assertIn(
            "numeric_representation", {d["category"] for d in report["differences"]}
        )
        self.assertTrue(any("options" in d["path"] for d in report["differences"]))
        self.assertTrue(
            any(row.get("unknown_option") == 35 for row in report["warnings"])
        )

    def test_lua_is_never_executed_and_opaque_is_reported(self):
        for i, text in enumerate(["bad=run()", "bad=1e500", "bad=1,bad=2"]):
            report = self.check(self.sample(str(i), extra=text), allow=[])
            self.assertIn("mission", report["opaque"])
            self.assertNotEqual(report["checks"]["contract"], "pass")

    def test_no_replace_no_escape(self):
        with self.assertRaises(FileExistsError):
            publish(self.base, b"changed")
        for i, member in enumerate(("../outside", "C:/abs", "MISSION", "a\\b")):
            path = self.sample(str(i))
            with zipfile.ZipFile(path, "a") as z:
                z.writestr(member, b"")
            with self.assertRaises(HarnessError):
                self.check(path)

    def test_debrief_preserves_conflicts_and_missing_upload(self):
        evidence = {
            "events": [
                {
                    "id": 1,
                    "event_type": "group_command",
                    "mission_time": 8,
                    "session_id": "one",
                    "payload": {"secret": "omit"},
                }
            ],
            "operations": [
                {"operation_id": "A", "session_epoch": "one", "effect": "unknown"}
            ],
            "acmi": {"status": "pass", "session_id": "two"},
            "output": str(self.root / "report"),
        }
        result = invoke(self.runtime, "debrief", "summarize", evidence)
        self.assertTrue(result["summary"]["conflicts"])
        self.assertEqual(result["summary"]["unresolved"], ["A"])
        self.assertNotIn("omit", result["markdown"])
        self.assertTrue((self.root / "report/summary.json").is_file())
        evidence.pop("output")
        evidence["acmi"] = str(self.root / "missing.json")
        self.assertTrue(
            invoke(self.runtime, "debrief", "summarize", evidence)["summary"]["gaps"]
        )

    @unittest.skipUnless(
        importlib.util.find_spec("dcs") is not None, "Install authoring for A05"
    )
    def test_pydcs_matrix_and_negative_controls(self):
        from dcs_harness_runtime.aircraft_catalog import AircraftCatalogRegistry

        for aircraft in ("J-11A", "Su-27", "Su-25T", "F-16C_50"):
            with self.subTest(aircraft=aircraft):
                path = self.root / (aircraft + ".miz")
                generated = invoke(
                    self.runtime,
                    "mission",
                    "create",
                    {"aircraft": aircraft, "markers": True, "output": path},
                )
                self.assertEqual(generated["checks"]["contract"], "pass")
                for contract in [
                    {
                        "aircraft_groups": [
                            {"name": "TestFlight", "unit_types": ["wrong"]}
                        ]
                    },
                    {"startup": {"resources": ["second.lua", "first.lua"]}},
                ]:
                    result = invoke(
                        self.runtime,
                        "mission",
                        "verify",
                        {"path": path, "contract": contract},
                    )
                    self.assertEqual(result["checks"]["contract"], "fail")
        store = AircraftCatalogRegistry(ROOT).stores("Su-27", limit=1)["stores"][0]
        plan = {
            "aircraft": "Su-27",
            "count": 2,
            "output": self.root / "formation.miz",
            "pylons": {str(store["allowed_pylons"][0]): store["clsid"]},
        }
        self.assertEqual(
            invoke(self.runtime, "mission", "create", plan)["checks"]["contract"],
            "pass",
        )
        with self.assertRaises(HarnessError):
            invoke(
                self.runtime,
                "mission",
                "create",
                {
                    **plan,
                    "output": self.root / "bad.miz",
                    "pylons": {"999": store["clsid"]},
                },
            )
