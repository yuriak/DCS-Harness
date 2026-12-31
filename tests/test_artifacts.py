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
                # The Windows writer normalizes separators even for malformed test records.
                z.writestr("a/b" if member == "a\\b" else member, b"")
            if member == "a\\b":
                path.write_bytes(path.read_bytes().replace(b"a/b", b"a\\b"))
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

    def weather(self, label, inner='"Caucasus"', outer=None, **options):
        path = self.sample(
            label, extra="theatre=" + inner + "," + options.pop("extra", ""), **options
        )
        if outer is not None:
            with zipfile.ZipFile(path, "a") as z:
                z.writestr("theatre", outer)
        return path

    def checked(self, path, command="verify", **overrides):
        field = "/mission/weather/season/temperature"
        return self.check(
            path,
            command,
            **{
                "allow": [field],
                "expect": {field: 13},
                "derived_members": ["theatre"],
                **overrides,
            },
        )

    def test_exact_derived_member_and_strict_default(self):
        import json

        for i, outer in enumerate((None, b"Caucasus")):
            self.base = self.weather(f"before{i}", outer=outer)
            report = self.checked(self.weather(f"after{i}", temp=13, outer=outer))
            self.assertEqual(report["checks"]["contract"], "pass")
            self.assertEqual(report["derived_changes"], [])
        self.base = self.weather("original2")
        path = self.weather("result", temp=13, outer=b"Caucasus")
        strict = self.checked(path, derived_members=[])
        self.assertEqual(strict["checks"]["contract"], "fail")
        row = next(d for d in strict["differences"] if d["path"] == "/theatre")
        self.assertEqual(strict["unexpected"], [row["change_id"]])
        report = self.checked(path)
        self.assertEqual(report["differences"], strict["differences"])
        self.assertEqual(report["unexpected"], [])
        self.assertEqual(report["waivers"], [])
        (derived,) = report["derived_changes"]
        for key in ("parent_digest", "output_digest"):
            self.assertEqual(report[key], derived[key])
        self.assertEqual(derived["change_id"], row["change_id"])
        recorded = self.checked(path, "record")
        self.assertEqual(report["derived_changes"], recorded["derived_changes"])
        self.assertEqual(
            json.loads((self.root / recorded["sidecar"]).read_bytes()), recorded
        )
        for rules in (["other"], None, "theatre", ["theatre", "theatre"]):
            with self.assertRaises(HarnessError):
                self.checked(path, derived_members=rules)
        for overrides in (
            {"parent_digest": "stale"},
            {"output_digest": "stale"},
            {"base": None},
        ):
            with self.assertRaises(HarnessError):
                self.checked(path, **overrides)
        with self.assertRaises(HarnessError):
            self.checked(path, "diff")
        self.assertEqual(
            self.checked(self.weather("wrong", temp=12))["checks"]["contract"], "fail"
        )

    def test_derived_member_rejects_substitution_and_aliases(self):
        import stat

        self.base = self.weather("start")
        for i, outer in enumerate(
            (
                b"",
                b"Caucasus\\n",
                b"Caucasus\\0",
                b"caucasus",
                b"\\xff",
                b" Caucasus",
                b"\\xef\\xbb\\xbfCaucasus",
            )
        ):
            result = self.checked(self.weather(f"bad{i}", temp=13, outer=outer))
            self.assertEqual(result["checks"]["contract"], "fail")
            self.assertFalse(result["derived_changes"])
        for i, inner in enumerate(('""', "' '", "false", "nil", "run()", '"Nevada"')):
            path = self.weather(f"map{i}", temp=13, inner=inner, outer=b"Nevada")
            self.assertNotEqual(self.checked(path)["checks"]["contract"], "pass")
        for i, (before, after) in enumerate(
            (
                (b"Caucasus", None),
                (b"Caucasus", b"foo"),
                (b"foo", b"foo"),
                (b"foo", b"Caucasus"),
            )
        ):
            self.base = self.weather(f"before{i}", outer=before)
            self.assertEqual(
                self.checked(self.weather(f"after{i}", temp=13, outer=after))["checks"][
                    "contract"
                ],
                "fail",
            )
        self.base = self.weather("clean")
        for i, name in enumerate(("THEATRE", "theatre/", "theatre/data")):
            path = self.weather(f"alias{i}", temp=13)
            with zipfile.ZipFile(path, "a") as z:
                z.writestr(name, b"")
            self.assertEqual(self.checked(path)["checks"]["contract"], "fail")
        for i, name in enumerate(("THEATRE", "theatre", "theatre/")):
            path = self.weather(f"collision{i}", temp=13, outer=b"Caucasus")
            with zipfile.ZipFile(path, "a") as z:
                if name == "theatre":
                    with self.assertWarns(UserWarning):
                        z.writestr(name, b"Caucasus")
                else:
                    z.writestr(name, b"Caucasus")
            with self.assertRaises(HarnessError):
                self.checked(path)
        invalid = self.weather("fake-directory", temp=13)
        with zipfile.ZipFile(invalid, "a") as z:
            info = zipfile.ZipInfo("theatre")
            info.external_attr = stat.S_IFDIR << 16
            z.writestr(info, b"Caucasus")
        with self.assertRaises(HarnessError):
            self.checked(invalid)

    def test_derived_member_never_covers_other_changes(self):
        self.base = self.weather("start")
        cases = [
            {"aircraft": "J-11A"},
            {"trigger": "changed"},
            {"trigger": "second.lua; first.lua"},
            {"fuel": "1300"},
            {"fuel": '"1200"'},
            {"option": "false"},
            {"extra": "modulation=1"},
            {"extra": "unknown={name=35,value=true}"},
            {"version": 21},
        ]
        for i, change in enumerate(cases):
            with self.subTest(change=change):
                path = self.weather(str(i), temp=13, outer=b"Caucasus", **change)
                report = self.checked(path)
                self.assertEqual(report["checks"]["contract"], "fail")
                self.assertEqual(len(report["derived_changes"]), 1)
                (other,) = report["unexpected"]
                row = next(d for d in report["differences"] if d["change_id"] == other)
                self.assertNotEqual(row["path"], "/theatre")
                if change.get("fuel") == '"1200"':
                    self.assertEqual(row["category"], "numeric_representation")
