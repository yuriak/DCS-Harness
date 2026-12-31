"""Static Addon reader. Only approved snapshot bytes may become executable."""

import hashlib
import json
import re
import stat
import tempfile
import zipfile
from pathlib import Path

from .control import reject

MANIFEST = "addon.json"
MAX_FILE = 8 << 20
MAX_TOTAL = 32 << 20
MAX_FILES = 512


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            reject("INVALID_ARGUMENT", "Duplicate JSON key.", key=key)
        result[key] = value
    return result


def safe_name(name):
    if (
        not isinstance(name, str)
        or len(name) > 240
        or any(ord(c) < 32 for c in name)
        or any(c in name for c in '\\:*?"<>|')
    ):
        reject("INVALID_ARGUMENT", "Invalid portable resource path.")
    parts = name.split("/")
    if len(parts) > 12 or any(
        not p
        or p in {".", ".."}
        or p.endswith((" ", "."))
        or re.match(r"(?i)^(con|prn|aux|nul|com[0-9]|lpt[0-9])(\.|$)", p)
        for p in parts
    ):
        reject("INVALID_ARGUMENT", "Unsafe Addon member.", member=name)
    return name


def validate(manifest):
    import jsonschema
    from packaging.version import Version
    from packaging.specifiers import SpecifierSet

    schema = json.loads(
        Path(__file__).with_name("addon.schema.json").read_text(encoding="utf8")
    )
    depth = [(manifest, 0)]
    while depth:
        item, level = depth.pop()
        if level > 16:
            reject("INVALID_ARGUMENT", "Manifest nesting limit exceeded.")
        if isinstance(item, (dict, list)):
            depth.extend(
                (v, level + 1)
                for v in (item.values() if isinstance(item, dict) else item)
            )
    try:
        jsonschema.validate(manifest, schema)
        Version(manifest["version"])
        if Version("2.1") not in SpecifierSet(manifest.get("core_api", ">=2,<3")):
            reject("ADDON_INCOMPATIBLE", "This Addon targets another Core API.")
    except (jsonschema.ValidationError, ValueError) as exc:
        reject("ADDON_INCOMPATIBLE", "Invalid Addon manifest.", reason=str(exc)[:300])
    names = {MANIFEST}
    for field in ("files", "skills", "examples"):
        for name in manifest.get(field, []):
            names.add(safe_name(name))
    for entry in manifest.get("entrypoints", []):
        if entry["file"] not in names or not entry["file"].endswith(".py"):
            reject("ADDON_INCOMPATIBLE", "Entrypoint must be a listed Python file.")
    if len(names) > MAX_FILES or len({n.casefold() for n in names}) != len(names):
        reject("INVALID_ARGUMENT", "Too many or colliding paths.")
    return sorted(names)


def unpack(source, dest):
    with zipfile.ZipFile(source) as archive:
        if len(archive.infolist()) > MAX_FILES:
            reject("INVALID_ARGUMENT", "Too many members.")
        seen = set()
        total = 0
        for info in archive.infolist():
            name = safe_name(
                info.orig_filename.removesuffix("/")
                if info.is_dir()
                else info.orig_filename
            )
            total += info.file_size
            mode = stat.S_IFMT(info.external_attr >> 16)
            if (
                name.casefold() in seen
                or info.flag_bits & 1
                or info.file_size > MAX_FILE
                or total > MAX_TOTAL
                or info.file_size > 150 * max(info.compress_size, 1)
                or mode not in (0, stat.S_IFDIR if info.is_dir() else stat.S_IFREG)
            ):
                reject("INVALID_ARGUMENT", "Unsafe archive member.", member=name)
            seen.add(name.casefold())
            if info.is_dir():
                continue
            target = dest / name
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as f:
                f.write(archive.read(info))
            if info.external_attr >> 16 & 0o100:
                target.chmod(0o700)


def read_tree(path):
    path = path.resolve(strict=True)
    if path.is_file():
        with tempfile.TemporaryDirectory() as temp:
            unpack(path, Path(temp))
            return read_tree(Path(temp))

    def read(name, limit):
        file = path / name
        if (
            not file.resolve().is_relative_to(path)
            or file.is_symlink()
            or not file.is_file()
        ):
            reject("INVALID_ARGUMENT", "Missing or escaping resource.", member=name)
        with file.open("rb") as f:
            content = f.read(limit + 1)
        if len(content) > limit:
            reject("INVALID_ARGUMENT", "Resource exceeds package limit.", member=name)
        return content

    raw = read(MANIFEST, 65536)
    manifest = json.loads(
        raw,
        object_pairs_hook=unique,
        parse_constant=lambda _: reject(
            "INVALID_ARGUMENT", "Nonfinite manifest number."
        ),
    )
    hashes = {}
    blob = {}
    total = 0
    for name in validate(manifest):
        data = raw if name == MANIFEST else read(name, MAX_FILE)
        total += len(data)
        if total > MAX_TOTAL:
            reject("INVALID_ARGUMENT", "Package exceeds total limit.")
        hashes[name] = hashlib.sha256(data).hexdigest()
        blob[name] = data
    digest = hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()
    return {"manifest": manifest, "digest": digest, "hashes": hashes}, blob


def snapshot(root, record, blob):
    root.mkdir(parents=True, exist_ok=True)
    dest = root / record["digest"]
    if not dest.exists():
        with tempfile.TemporaryDirectory(dir=root) as temp:
            staging = Path(temp) / "package"
            for name, data in blob.items():
                target = staging / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
                if name.startswith("scripts/") and not target.suffix:
                    target.chmod(0o700)
            staging.rename(dest)
    if read_tree(dest)[0]["digest"] != record["digest"]:
        reject("TRUST_REQUIRED", "Local snapshot has changed.")
    return dest


def pack(source, output):
    record, blob = read_tree(source)
    for name, data in blob.items():
        parts = name.split("/")
        hidden = any(x.startswith(".") for x in parts) and name not in (
            ".claude-plugin/plugin.json",
            ".codex-plugin/plugin.json",
        )
        if (
            hidden
            or "__pycache__" in parts
            or re.search(
                r"(?i)(credential|secret|token|history|transcript|\.env|\.pem|\.key|\.sqlite|\.log|\.acmi|\.miz|\.exe|\.dll|\.pyc|\.so$)",
                name,
            )
            or b"\0" in data
            or re.search(
                rb"(?i)(BEGIN [A-Z ]*PRIVATE KEY|(?:api_key|password|token)\s*[:=]\s*['\"][^'\"]{8,}|/home/[^/\s]+/|/Users/[^/\s]+/|[a-z]:[\\/]+Users[\\/])",
                data,
            )
        ):
            reject(
                "TRUST_REQUIRED",
                "Review personal, binary or restricted material.",
                member=name,
            )
        data.decode("utf8")
    with output.open("xb") as stream, zipfile.ZipFile(stream, "w") as archive:
        for name, data in blob.items():
            info = zipfile.ZipInfo(name)
            info.external_attr = (
                0o100700 if name.startswith("scripts/") else 0o100600
            ) << 16
            archive.writestr(info, data)
    return record
