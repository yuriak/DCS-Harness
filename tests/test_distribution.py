"""A10 + A17. Exercise official package files only in an explicitly selected suite."""

import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools/src/py"))
from dcs_harness_runtime.packages import read_tree
from dcs_harness_runtime.resident import CapabilityRuntime


def load_tests(loader, tests, pattern):
    return tests if os.environ.get("DCS_REVIEWED_ADDONS") else unittest.TestSuite()


class Distribution(unittest.TestCase):
    def test_reviewed_exports(self):
        tree = Path(os.environ["DCS_REVIEWED_ADDONS"])
        paths = list(tree.glob("*/addon.json"))
        catalog = json.loads((tree / "catalog.json").read_text(encoding="utf8"))
        indexed = {r["id"]: r for r in catalog["packages"]}
        self.assertTrue(paths)
        self.assertEqual(len(indexed), len(catalog["packages"]))
        self.assertEqual(set(indexed), {p.parent.name for p in paths})
        for manifest in paths:
            if manifest.parent.name in os.getenv("DCS_EXCLUDED_PACKAGES", "").split(
                ","
            ):
                continue
            with (
                self.subTest(package=manifest.parent.name),
                tempfile.TemporaryDirectory() as temp,
            ):
                root = Path(temp)
                with CapabilityRuntime(root, mode="resident") as rt:
                    archive = root / "package.zip"
                    package = rt.addons.invoke(
                        "pack", {"path": manifest.parent, "output": archive}
                    )
                    item = rt.addons.invoke("import", {"path": archive})
                    self.assertEqual(item["digest"], package["digest"])
                    key = item["id"]
                    record = read_tree(manifest.parent)[0]
                    expected = indexed[key]
                    self.assertEqual(record["digest"], expected["digest"])
                    self.assertEqual(record["hashes"], expected["hashes"])
                    self.assertEqual(
                        {k: expected[k] for k in record["manifest"]}, record["manifest"]
                    )
                    rt.addons.invoke("plan", {"id": key})
                    rt.addons.invoke("enable", {"id": key, "trust": item["digest"]})
                    self.assertTrue(rt.addons.examples("list", {})["items"])
                    self.assertEqual(
                        rt.addons.invoke("disable", {"id": key})["state"], "disabled"
                    )
                    rt.addons.invoke("remove", {"id": key})
                    self.assertTrue(manifest.is_file())
                    again = rt.addons.invoke("import", {"path": archive})
                    self.assertFalse(again["enabled"] or again["trusted"])
                    self.assertEqual(again["digest"], item["digest"])
                    rt.addons.invoke("remove", {"id": key})
                    print(
                        "package",
                        key,
                        record["digest"],
                        hashlib.sha256(archive.read_bytes()).hexdigest(),
                        "reimported",
                    )
