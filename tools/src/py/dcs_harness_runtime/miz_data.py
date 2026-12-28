"""Bounded, data-only mission archive reader. Never evaluate a Lua chunk."""

from __future__ import annotations

import hashlib
import io
import json
import math
import re
import stat
import zipfile
from functools import lru_cache
from pathlib import PurePosixPath, PureWindowsPath

MIB = 1024 * 1024
MAX_BYTES = 128 * MIB
MAX_DIFF = 2000
TABLE = re.compile(r"mission|options|warehouses|l10n/[^/]+/(?:dictionary|mapResource)")
GRAMMAR = r"""
start: NAME "=" table ";"?
table: "{" (pair ((","|";") pair)* (","|";")?)? "}"
pair: "[" key "]" "=" value | NAME "=" value
?key: string | number
?value: table | string | number | "true" -> yes | "false" -> no | "nil" -> null
number: SIGNED_NUMBER
string: /"(?:[^"\\]|\\[\s\S])*"|'(?:[^'\\]|\\[\s\S])*'/
%import common.CNAME -> NAME
%import common.SIGNED_NUMBER
%import common.WS
%ignore WS
%ignore /--[^\r\n]*/
"""
ESCAPES = dict(zip("abfnrtv\\\"'\n", "\a\b\f\n\r\t\v\\\"'\n"))


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def canonical(data):
    return json.dumps(
        data, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
    ).encode()


def _escape(match):
    code = match[1]
    if code.isdecimal() and int(code) <= 127:
        return chr(int(code))
    if code not in ESCAPES:
        raise ValueError("Unsupported Lua escape")
    return ESCAPES[code]


@lru_cache(maxsize=1)
def _parser():
    from lark import Lark, Transformer

    class Data(Transformer):
        def start(self, items):
            return str(items[0]), items[1]

        def string(self, items):
            return re.sub(r"\\([0-9]{1,3}|[\s\S])", _escape, items[0][1:-1])

        def number(self, items):
            n = items[0]
            return int(n) if re.fullmatch(r"[+-]?\d+", n) else float(n)

        def table(self, items):
            result = {}
            for key, value in items:
                if key in result:
                    raise ValueError("Duplicate Lua table key")
                result[key] = value
            return result

        def pair(self, items):
            key, value = items
            if isinstance(key, float):
                raise ValueError("Non-integral key syntax")
            return (str(key) if isinstance(key, str) else key), value

        def yes(self, _):
            return True

        def no(self, _):
            return False

        def null(self, _):
            return None

    return Lark(GRAMMAR, parser="lalr", transformer=Data())


def label(key):
    # Numeric indices and string keys remain distinct in paths and evidence.
    if isinstance(key, int):
        return f"#{key}"
    return "#" + key if key.startswith("#") else key


def pointer(parts):
    return "/" + "/".join(label(p).replace("~", "~0").replace("/", "~1") for p in parts)


def portable(value):
    if isinstance(value, dict):
        return {label(k): portable(v) for k, v in value.items()}
    if isinstance(value, float) and not math.isfinite(value):
        return {"non_finite": str(value)}
    return value


def walk(value, parts):
    if len(parts) > 96:
        raise ValueError("Nested mission table exceeds depth limit")
    yield parts, value
    if isinstance(value, dict):
        for k, v in value.items():
            yield from walk(v, (*parts, k))


def safe_name(info):
    name = info.filename
    win = PureWindowsPath(name)
    mode = stat.S_IFMT(info.external_attr >> 16)
    if (
        info.orig_filename != name
        or "\\" in name
        or ":" in name
        or win.drive
        or not name.strip("/")
        or any(ord(c) < 32 for c in name)
        or mode not in (0, stat.S_IFREG, stat.S_IFDIR)
        or (mode == stat.S_IFDIR or info.external_attr & 0x10)
        and not info.is_dir()
        or info.flag_bits & 1
        or any(
            part in ("", ".", "..")
            or part.rstrip(" .") != part
            or PureWindowsPath(part).is_reserved()
            for part in name.rstrip("/").split("/")
        )
    ):
        raise ValueError("Unsafe mission member")
    if info.file_size > 32 * MIB or info.file_size > max(1, info.compress_size) * 300:
        raise ValueError("Oversized or highly compressed member")
    return name


def open_archive(raw):
    members, tables, opaque, warnings = {}, {}, {}, []
    try:
        opened = zipfile.ZipFile(io.BytesIO(raw), metadata_encoding="utf-8")
    except UnicodeDecodeError:
        opened = zipfile.ZipFile(io.BytesIO(raw))
    with opened as archive:
        infos = archive.infolist()
        if len(infos) > 4096 or sum(i.file_size for i in infos) > MAX_BYTES:
            raise ValueError("Archive limits exceeded")
        names = [safe_name(i).rstrip("/").casefold() for i in infos]
        if len(set(names)) != len(names):
            raise ValueError("Ambiguous archive member name")
        for info in infos:
            if info.is_dir():
                continue
            name = info.filename
            data = archive.read(info)
            members[name] = {"sha256": digest(data), "bytes": len(data)}
            if not TABLE.fullmatch(name):
                continue
            try:
                if (
                    len(data) > 12 * MIB
                    or data.count(b"=") > 300000
                    or re.search(rb"--\[=*\[", data)
                ):
                    raise ValueError(
                        "Unsupported syntax or table exceeds parser budget"
                    )
                root, value = _parser().parse(
                    data.decode("utf-8-sig").replace("\r\n", "\n")
                )
                if root != PurePosixPath(name).name:
                    raise ValueError("Unexpected variable")
                for parts, item in walk(value, (name,)):
                    if isinstance(item, float) and not math.isfinite(item):
                        raise ValueError("Non-finite number at " + pointer(parts))
                    if (
                        isinstance(item, dict)
                        and len(warnings) < 128
                        and item.get("name") == 35
                        and "value" in item
                    ):
                        warnings.append(
                            {
                                "path": pointer(parts),
                                "unknown_option": 35,
                                "parameters": portable(item),
                            }
                        )
                    if (
                        parts[-1] == "fuel"
                        and isinstance(item, str)
                        and len(warnings) < 128
                    ):
                        warnings.append(
                            {
                                "path": pointer(parts),
                                "fuel_raw": item,
                                "numeric_view": fuel(item),
                            }
                        )
                tables[name] = value
            except ImportError:
                opaque[name] = "Lark unavailable"
            except Exception as exc:
                opaque[name] = f"{type(exc).__name__}: {str(exc)[:180]}"
    missing = [
        name
        for name in ("mission", "options", "warehouses", "l10n/DEFAULT/dictionary")
        if name not in members
    ]
    for name, value in tables.items():
        if name.endswith("/mapResource"):
            for key, fn in value.items():
                rel = name.rsplit("/", 1)[0] + "/" + str(fn)
                if rel not in members:
                    missing.append(f"{name}/{key} -> {rel}")
    return {
        "members": members,
        "directories": [i.filename for i in infos if i.is_dir()],
        "tables": tables,
        "opaque": opaque,
        "missing": missing,
        "warnings": warnings[:128],
    }


def derived_theatre(before, after, changes, parent_digest, output_digest):
    """Account for one redundant root file, never an edit to an existing one."""

    def reject(reason):
        return [], [{"code": "THEATRE_MISMATCH", "path": "/theatre", "reason": reason}]

    maps = []
    for archive in (before, after):
        if archive["missing"] or archive["opaque"]:
            return reject("Incomplete archive or unreadable Lua")
        name = archive["tables"]["mission"].get("theatre")
        if (
            not isinstance(name, str)
            or not name
            or name != name.strip()
            or any(ord(c) < 32 or c in "/\\\ufeff" for c in name)
        ):
            return reject("Invalid mission.theatre")
        maps.append(name)
        for key in (*archive["directories"], *archive["members"]):
            if key.split("/")[0].casefold() == "theatre" and key != "theatre":
                return reject("Alias or directory at theatre")
        raw = name.encode("utf-8")
        member = archive["members"].get("theatre")
        if member is not None and member != {"bytes": len(raw), "sha256": digest(raw)}:
            return reject("Root file differs from UTF-8 mission.theatre")
    if maps[0] != maps[1]:
        return reject("Mission map changed")
    if "theatre" not in after["members"]:
        if "theatre" in before["members"]:
            return reject("Root file removed")
        return [], []
    if "theatre" in before["members"]:
        return [], []
    change = next(
        d for d in changes if d["path"] == "/theatre" and d["category"] == "bytes"
    )
    return [
        {
            "rule": "theatre.utf8.v1",
            "reason": "New root file exactly encodes unchanged mission.theatre",
            "change_id": change["change_id"],
            "parent_digest": parent_digest,
            "output_digest": output_digest,
        }
    ], []


def fuel(value):
    if isinstance(value, str) and re.fullmatch(r"\d+(?:\.\d+)?", value):
        return float(value) if math.isfinite(float(value)) else None
    return value if type(value) in (int, float) else None


ABSENT = object()


def summary(value):
    if value is ABSENT:
        return {"missing": True}
    value = portable(value)
    payload = canonical(value)
    return (
        value
        if len(payload) < 1024
        else {"sha256": digest(payload), "bytes": len(payload)}
    )


def by_identity(table, key):
    if not isinstance(table, dict):
        return None
    index = {}
    for n, row in table.items():
        if (
            not isinstance(row, dict)
            or type(row.get(key)) is not int
            or row[key] in index
        ):
            return None
        index[row[key]] = (n, row)
    return index


def differences(before, after):
    changes = []

    def add(path, old, new, category, identity, layer="lua"):
        if len(changes) >= MAX_DIFF:
            raise ValueError("Too many changes. Narrow the editing step.")
        row = dict(
            path=pointer(path),
            old=summary(old),
            new=summary(new),
            category=category,
            identity=identity,
            layer=layer,
        )
        row["change_id"] = digest(canonical(row))
        changes.append(row)

    def descend(old, new, path, identity):
        if isinstance(old, dict) and isinstance(new, dict):
            field = {"country": "id", "group": "groupId", "units": "unitId"}.get(
                path[-1]
            )
            if field:
                left, right = by_identity(old, field), by_identity(new, field)
                if left is not None and right is not None:
                    for key in sorted(set(left) | set(right)):
                        i, a = left.get(key, (None, ABSENT))
                        j, b = right.get(key, (None, ABSENT))
                        ident = f"{field}={key}"
                        p = (*path, "@" + ident)
                        if i != j and a is not ABSENT and b is not ABSENT:
                            add((*p, "@index"), i, j, "order", ident)
                        descend(a, b, p, ident)
                    return
                identity = "ambiguous"
            for k in sorted(set(old) | set(new), key=label):
                descend(old.get(k, ABSENT), new.get(k, ABSENT), (*path, k), identity)
        elif old != new or isinstance(old, bool) != isinstance(new, bool):
            kind = "semantic"
            if path[-1] == "fuel" and fuel(old) is not None and fuel(old) == fuel(new):
                kind = "numeric_representation"
            add(path, old, new, kind, identity)

    for name in sorted(set(before["members"]) | set(after["members"])):
        old, new = (v["members"].get(name, ABSENT) for v in (before, after))
        if old == new:
            continue
        if name in before["tables"] and name in after["tables"]:
            start = len(changes)
            descend(before["tables"][name], after["tables"][name], (name,), name)
            if len(changes) == start:
                add((name,), old, new, "format", name, "archive")
        else:
            kind = "opaque" if TABLE.fullmatch(name) else "bytes"
            add((name,), old, new, kind, name, "archive")
    return changes
