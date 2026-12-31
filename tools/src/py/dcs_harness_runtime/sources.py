"""Read-only product source selection. Never execute code from a discovered tree."""

import hashlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path


def git(root, *args):
    if not (root / ".git").exists() or not shutil.which("git"):
        return None
    try:
        return subprocess.check_output(
            ["git", "-C", str(root), *args],
            timeout=5,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf8",
        ).strip()
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return None


def metadata(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 4_194_304:
        return {}
    try:
        result = json.loads(path.read_bytes())
        return result if isinstance(result, dict) else {}
    except (ValueError, RecursionError, OSError):
        return {}


def source(root, override=None, *, details=False):
    explicit = override or os.environ.get("DCS_HARNESS_ADDONS")
    root = Path(root).resolve()
    manifest = metadata(root / "distribution.json")
    choices = (
        [("override", Path(explicit))]
        if explicit
        else [
            ("bundle" if manifest else "submodule", root / "addons"),
            ("legacy", root.parent / "DCS-Harness-Addons"),
            ("legacy", root / ".local/DCS-Harness-Addons"),
        ]
    )
    kind, path = next(
        ((k, p) for k, p in choices if (p / "catalog.json").is_file()), choices[0]
    )
    path = path.resolve()
    catalog = metadata(path / "catalog.json")
    rows = catalog.get("packages")
    valid = (
        isinstance(rows, list)
        and 0 < len(rows) <= 512
        and all(
            isinstance(row, dict)
            and isinstance(row.get("id"), str)
            and re.fullmatch(r"[a-z][a-z0-9_-]*(?:\.[a-z][a-z0-9_-]*)+", row["id"])
            and row["id"] == row.get("path")
            and isinstance(row.get("title"), str)
            and all(
                isinstance(row.get(k, []), list)
                and all(isinstance(v, str) for v in row.get(k, []))
                for k in ("skills", "examples", "provides")
            )
            and "provides" in row
            and isinstance(row.get("discovery", {}), dict)
            and isinstance(row.get("discovery", {}).get("keywords", []), list)
            and all(
                isinstance(w, str) for w in row.get("discovery", {}).get("keywords", [])
            )
            for row in rows
        )
    )
    valid = bool(valid and len({row["id"] for row in rows}) == len(rows))
    info = {
        "kind": kind,
        "path": str(path),
        "available": valid,
        "version": catalog.get("version"),
        "count": len(rows) if valid else 0,
        "repair": "git submodule update --init -- addons"
        if (root / ".git").exists()
        else "Use a complete distribution or set DCS_HARNESS_ADDONS to an unpacked collection.",
    }
    if details:
        pin = (git(root, "ls-files", "--stage", "--", "addons") or "").split()
        pin = (
            pin[1]
            if len(pin) > 1 and pin[0] == "160000"
            else manifest.get("addons_base")
        )
        actual = git(path, "rev-parse", "HEAD")
        status = git(path, "status", "--porcelain", "--untracked-files=all")
        if kind == "bundle":
            info.update(
                draft=manifest.get("draft"),
                catalog_matches_manifest=hashlib.sha256(
                    (path / "catalog.json").read_bytes()
                ).hexdigest()
                == manifest.get("files", {}).get("addons/catalog.json")
                if valid
                else False,
            )
        if explicit and not valid:
            info["repair"] = "Check DCS_HARNESS_ADDONS or remove the override."
        info.update(
            pin=pin,
            head=actual,
            dirty=status != "" if status is not None else None,
            aligned=bool(pin and actual == pin and status == "") if actual else None,
        )
    return path, info, rows if valid else []


def bundled_revision(root, relative):
    """Verify pinned sources after unpacking, including untracked source additions."""
    data = metadata(root / "distribution.json")
    pin = data.get("upstream", {}).get(relative)
    if not pin:
        return None
    hashes = {k: v for k, v in data["files"].items() if k.startswith(relative + "/")}
    if not hashes:
        return None
    for f in (root / relative).rglob("*"):
        name = f.relative_to(root).as_posix()
        if f.is_symlink():
            return None
        if not f.is_file():
            continue
        if name not in hashes and (
            "__pycache__" in f.parts
            or f.relative_to(root / relative).parts[0] in ("build", "pydcs.egg-info")
        ):
            continue
        if hashes.pop(name, None) != hashlib.sha256(f.read_bytes()).hexdigest():
            return None
    return None if hashes else pin
