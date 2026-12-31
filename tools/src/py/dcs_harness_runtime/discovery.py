"""Search manifests as untrusted data. Installation and execution are separate."""

import os
import platform
import re
import sys
from pathlib import Path

from .control import reject
from .packages import read_tree
from .sources import source

TOOLS = {
    "mission overview": "任务 概览 分析 航路 设计 时长 距离 多人 mission miz route timing inspect slots",
    "mission create": "生成 创作 创建 空白 机型 create aircraft new mission",
    "mission diff": "修改 对比 另存 编辑器 compare diff changes",
    "mission verify": "检查 验证 玩家 合约 verify contract",
    "mission edit": "改编 温度 修改 天气 edit weather temperature",
    "debrief summarize": "复盘 战报 事件 证据 成绩 debrief evidence",
    "session refresh": "现局 状态 观察 玩家 只读 live session observe",
    "watch wait": "变化 等待 监控 观察 事件 位置 触发 wait changes movement events",
    "control takeover": "接管 撤权 takeover emergency",
    "catalog aircraft-search": "目录 机型 aircraft catalog loadout 挂载",
    "geo search": "地理 坐标 地图 geo map",
    "addons init": "开发 扩展 插件 build plugin",
    "inbox wait": "提醒 通知 收件箱 passive inbox",
}


def discover(rt, a):
    path, info, rows = source(rt.repository_root)
    q = str(a.get("query") or " ".join(a.get("_", []))).casefold()
    if len(q) > 512:
        reject("INVALID_ARGUMENT", "Use a short search phrase.")
    words = re.findall(r"[a-z0-9_.-]+|[\u3400-\u9fff]+", q)[:12]

    def match(text):
        text = text.casefold()
        return [
            w
            for w in words
            if w in text or any(len(k) > 1 and k in w for k in text.split())
        ]

    choices = []
    for cmd, words_of in TOOLS.items():
        hit = match(cmd + " " + words_of)
        if hit or not words:
            choices.append(
                {"operation": cmd, "matched": hit, "next": "describe " + cmd}
            )
    with rt.addons.lock:
        installed = {
            k: dict(v["manifest"], digest=v["digest"], enabled=v["enabled"])
            for k, v in rt.addons.records.items()
        }
    for row in rows + list(installed.values()):
        key = row["id"]
        local = installed.get(key)
        if local and row is not local and local["digest"] == row.get("digest"):
            continue
        tags = row.get("discovery", {})
        text = " ".join(
            [key, row["title"], *row["provides"], *tags.get("keywords", [])]
        )
        hit = match(text)
        if words and not hit:
            continue
        enabled = row.get("enabled", False) if row is local else False
        files = row.get("skills", []) + row.get("examples", [])
        first = files[0] if files else None
        choices.append(
            {
                "id": key,
                "title": row["title"],
                "matched": hit,
                "provides": row["provides"],
                "effects": row.get("effects", []),
                "source": "installed" if row is local else info["kind"],
                "installed": row is local,
                "enabled": enabled,
                "available": row is local or (path / key / "addon.json").is_file(),
                "environment": "unverified"
                if row.get("external")
                else "check dependencies",
                "requires": row.get("requires", []),
                "guide": first,
                "operations": tags.get("operations", {}),
                "next": ("examples show" if enabled else "addons read")
                if first
                else "addons plan"
                if row is local
                else "addons inspect",
                "args": dict(
                    id=key,
                    **({"official": True} if local and row is not local else {}),
                    **({"path": first} if first else {}),
                ),
                "fallback": tags.get("fallback"),
            }
        )
    choices.sort(
        key=lambda x: (-len(x["matched"]), not x.get("enabled"), not x.get("installed"))
    )
    return {
        "source": info,
        "matches": choices[: min(50, max(1, int(a.get("limit", 12))))],
        "total": len(choices),
        "next": "describe NAME OPERATION" if choices else "capabilities",
    }


def official(rt, a):
    path, info, rows = source(rt.repository_root)
    key = a["id"]
    row = next((r for r in rows if r["id"] == key), None)
    if not row:
        reject(
            "CAPABILITY_UNAVAILABLE",
            "Package missing from selected catalog.",
            source=info,
        )
    folder = path / key
    if folder.is_symlink():
        reject("INVALID_ARGUMENT", "Choose a non-linked package directory.")
    record, blob = read_tree(folder)
    if record["digest"] != row.get("digest") or record["manifest"]["id"] != key:
        reject(
            "TRUST_REQUIRED",
            "Source differs from catalog. Review local changes or restore the pinned copy.",
        )
    return folder, record, blob


def guide(rt, a):
    key = a["id"]
    with rt.addons.lock:
        if key in rt.addons.records and not a.get("official"):
            rec = rt.addons.records[key]
            record, blob = read_tree(rt.addons.root / "snapshots" / rec["digest"])
            if record["digest"] != rec["digest"]:
                reject("TRUST_REQUIRED", "Snapshot changed.")
        else:
            _, record, blob = official(rt, a)
    m = record["manifest"]
    allowed = m.get("skills", []) + m.get("examples", [])
    name = a.get("path") or next(iter(allowed), None)
    if name not in allowed:
        reject("INVALID_ARGUMENT", "Choose indexed content.", available=allowed)
    return {
        "id": key,
        "path": name,
        "files": allowed,
        "text": blob[name][:65536].decode("utf8", "replace"),
        "truncated": len(blob[name]) > 65536,
        "executable": False,
    }


def platform_report(rt):
    win = os.name == "nt"
    wsl = "microsoft" in platform.release().lower()
    roots = [Path.home()]
    if wsl and Path("/mnt/c/Users").is_dir():
        try:
            roots.extend(sorted(Path("/mnt/c/Users").iterdir())[:32])
        except OSError:
            pass

    def exists(paths):
        return [str(p) for p in paths if p.is_dir()]

    profiles = exists(p for home in roots for p in (home / "Saved Games").glob("DCS*"))
    bases = (
        [Path(os.environ.get("PROGRAMFILES", "C:/Program Files"))]
        if win
        else [Path("/mnt/c/Program Files"), Path("/mnt/d/Program Files")]
        if wsl
        else []
    )
    installs = exists(
        p
        for base in bases
        for p in (
            base / "Eagle Dynamics/DCS World",
            base / "Eagle Dynamics/DCS World OpenBeta",
            base.parent / "Program Files (x86)/Steam/steamapps/common/DCSWorld",
        )
    )
    config = rt.context.environment.get("dcs", {})
    if config.get("install_dir"):
        installs.insert(0, config["install_dir"])
    if config.get("saved_games_dir"):
        profiles.insert(0, config["saved_games_dir"])
    profiles = list(dict.fromkeys(profiles))
    installs = list(dict.fromkeys(installs))
    return {
        "paths": [
            {
                "folder": p,
                "exists": Path(p).is_dir(),
                "binary": (Path(p) / "bin/DCS.exe").is_file(),
                "grpc_mod": (Path(p) / "Mods/tech/DCS-gRPC").is_dir(),
            }
            for p in profiles + installs
        ],
        "platform": "windows" if win else "wsl" if wsl else sys.platform,
        "configured": rt.context.environment.get("host_paths", {}),
        "configured_client": rt.context.environment.get("grpc", {}).get("client_host"),
        "saved_games": profiles,
        "installations": installs,
        "basis": "configured paths and standard folders, no network probes",
        "next": "Select a profile explicitly. Keep the configured client address distinct from the listener.",
    }


# Required and optional fields for the high-level routes. Low-level providers
# retain their generated or provider-owned command descriptions.
FIELDS = {
    "mission overview": "path ?query ?offset ?limit",
    "mission edit": "path output parent_digest changes",
    "mission create": "output ?aircraft ?country ?terrain ?group ?skill ?count ?start ?waypoints ?temperature ?pylons ?stores",
    "mission verify": "path ?base ?contract ?expect ?allow ?parent_digest ?output_digest",
    "mission diff": "base path ?allow ?expect",
    "mission inspect": "path ?readback",
    "mission accept": "base path history change_id reason",
    "addons inspect": "?id ?path",
    "addons read": "id ?path ?official",
    "addons import": "?id ?path ?digest ?replace",
    "addons plan": "id ?providers",
    "addons enable": "id ?approval ?providers ?trust ?trust_dependencies",
    "addons rollback": "id digest",
    "addons run": "id command ?args ?instance ?guard",
    "addons cleanup": "id ?instance ?guard",
    "addons disable": "id ?guard",
    "addons init": "id path ?title ?kind",
    "addons link": "path ?replace",
    "addons pack": "path output",
    "addons remove": "id",
    "watch wait": "?events ?sample ?cursor ?wait_id ?timeout ?until_sim",
    "watch cancel": "wait_id",
    "resident shutdown": "resident_instance_id",
    "control resume": "session_epoch workspace_id generation resident_instance_id",
    "control verify": "operation_id",
    "control evidence": "operation_id evidence_refs",
    "session attach": "?units ?expect ?libraries",
    "debrief summarize": "?session_id ?events ?operations ?acmi ?alignment ?notes ?decisions ?output",
    "inbox claim": "owner session_epoch ?binding_id ?generation ?limit ?lease_s",
    "inbox wait": "owner session_epoch ?binding_id ?generation ?limit ?timeout_s",
    "inbox ack": "delivery_id lease_generation receipt ?binding_id ?generation",
    "subscriptions add": "source owner session_epoch ?filter ?cursor ?binding_id ?generation",
    "subscriptions emit": "owner session_epoch action ?data",
    "control history": "?session_epoch",
    "control install": "guard",
    "capabilities find": "?query ?limit",
    "examples show": "id path",
}


def describe(rt, name, op, commands):
    if name in commands:
        choices = commands[name].split()
        if op and op not in choices:
            reject("COMMAND_NOT_FOUND", "Select a listed operation.", commands=choices)
        fields = {}
        for c in [op] if op else choices:
            key = name + " " + c
            if key in FIELDS:
                terms = FIELDS[key].split()
                fields[c] = {
                    "required": [k for k in terms if not k.startswith("?")],
                    "optional": [k[1:] for k in terms if k.startswith("?")],
                }
        return {
            "name": name,
            "commands": choices,
            "api": 2,
            "inputs": fields,
            "transport": "--args-json @file or - for stdin",
            "guide": "docs/workflows.md",
        }
    with rt.addons.lock:
        item = rt.addons.records.get(name)
        row = (
            item["manifest"]
            if item
            else next(
                (i for i in source(rt.repository_root)[2] if i["id"] == name), None
            )
        )
        if row:
            ops = row.get("discovery", {}).get("operations", {})
            if op and op not in ops:
                reject("COMMAND_NOT_FOUND", "Check package guide.", operations=ops)
            return {
                "name": name,
                "commands": ops,
                "installed": bool(item),
                "enabled": bool(item and item["enabled"]),
                "effects": row.get("effects", []),
                "skills": row.get("skills", []),
                "next": "addons read",
                "args": {"id": name},
            }
    result = rt.describe_plugin(name)[0]
    if op and op not in result.get("commands", {}):
        reject("COMMAND_NOT_FOUND", "Check provider description.")
    return result
