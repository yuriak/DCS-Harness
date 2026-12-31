"""Reproducible source delivery for Windows and Linux. No runtime or game files."""

import argparse
import hashlib
import io
import json
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/src/py"))
from dcs_harness_runtime.sources import source


def git(root, *args):
    return subprocess.check_output(["git", "-C", root, *args])


def snapshot(root, working):
    args = ["ls-files", "-z"]
    if working:
        args += ["--cached", "--others", "--exclude-standard"]
    for name in sorted(set(git(root, *args).decode().split("\0")) - {""}):
        p = root / name
        if p.is_symlink():
            raise ValueError(name)
        if p.is_dir() or working and not p.exists():
            continue
        if name.startswith(("runtime/", "dev/", ".local/", "config/environment.yaml")):
            continue
        yield name, p.read_bytes()


def make(output, working):
    tree, info, packages = source(ROOT, details=True)
    if not packages or info["kind"] != "submodule":
        raise ValueError("Initialize addons and remove overrides.")
    dirty = bool(git(ROOT, "status", "--porcelain", "--untracked-files=all"))
    if not working and (dirty or not info["aligned"]):
        raise ValueError(
            "Use clean paired checkouts or explicitly choose --working-tree for a local draft."
        )
    entries = dict(snapshot(ROOT, working))
    entries.update(("addons/" + k, v) for k, v in snapshot(tree, working))
    visible = {
        k.split("/")[1]
        for k in entries
        if k.startswith("addons/") and k.count("/") == 2 and k.endswith("/addon.json")
    }
    if visible != {i["id"] for i in packages}:
        raise ValueError("Package inventory differs from the catalog.")
    for item in packages:
        hashes = item["hashes"]
        if (
            hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()
            != item["digest"]
        ):
            raise ValueError("Catalog digest does not match its file list.")
        if any(
            hashlib.sha256(entries["addons/" + item["id"] + "/" + name]).hexdigest()
            != sha
            for name, sha in hashes.items()
        ):
            raise ValueError("Rebuild catalog before packaging.")
    meta = {
        "product": tomllib.loads(entries["pyproject.toml"].decode())["project"][
            "version"
        ],
        "core_base": git(ROOT, "rev-parse", "HEAD").decode().strip(),
        "addons_base": info["head"],
        "gitlink": info["pin"],
        "collection": info["version"],
        "draft": working,
        "upstream": {},
    }
    for component in ("pydcs", "dcs-grpc"):
        path = "third_party/" + component
        pin = json.loads(entries["tools/upstream.json"])[component.replace("-", "_")][
            "commit"
        ]
        if git(ROOT, "rev-parse", "HEAD:" + path).decode().strip() != pin:
            raise ValueError("Check source pin " + path)
        with zipfile.ZipFile(
            io.BytesIO(git(ROOT / path, "archive", "--format=zip", pin))
        ) as archive:
            for item in archive.infolist():
                if not item.is_dir():
                    if item.external_attr >> 28 == 10:
                        raise ValueError("Unexpected symbolic link")
                    entries[path + "/" + item.filename] = archive.read(item)
        meta["upstream"][path] = pin
    meta["files"] = {
        k: hashlib.sha256(v).hexdigest() for k, v in sorted(entries.items())
    }
    entries["distribution.json"] = json.dumps(meta, sort_keys=True, indent=2).encode()
    output.parent.mkdir(exist_ok=True, parents=True)
    with zipfile.ZipFile(output, "x", zipfile.ZIP_DEFLATED) as z:
        for name, raw in sorted(entries.items()):
            zi = zipfile.ZipInfo(name)
            zi.create_system = 3
            zi.external_attr = (0o100755 if name.endswith(".sh") else 0o100644) << 16
            z.writestr(zi, raw, compress_type=zipfile.ZIP_DEFLATED, compresslevel=6)
    sha = hashlib.sha256(output.read_bytes()).hexdigest()
    output.with_name(output.name + ".sha256").write_text(
        sha + "  " + output.name + "\n", encoding="ascii"
    )
    print(
        json.dumps(
            {
                "path": str(output),
                "sha256": sha,
                "count": len(entries),
                "draft": working,
            }
        )
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output", type=Path)
    cli.add_argument(
        "--working-tree",
        action="store_true",
        help="Include non-ignored changes and new public files. Review before sharing.",
    )
    opts = cli.parse_args()
    make(opts.output, opts.working_tree)
