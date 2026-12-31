"""Player launcher. No DCS, account, installation or network changes on startup."""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def run(tool, *args):
    return subprocess.call(
        [sys.executable, str(ROOT / "tools/src/py" / tool), *args], cwd=ROOT
    )


def fetch(profile):
    if not (ROOT / ".git").exists():
        print("Extract the full distribution or clone with Git.", file=sys.stderr)
        return 1
    paths = ["addons"]
    if profile in ("author", "full", "development"):
        paths.append("third_party/pydcs")
    if profile in ("live", "full", "development"):
        paths.append("third_party/dcs-grpc")
    for name in paths:
        path = ROOT / name
        if (
            path.is_symlink()
            or path.exists()
            and (not path.is_dir() or any(path.iterdir()))
        ):
            print("Preserved existing", name)
            continue
        if subprocess.call(
            ["git", "submodule", "update", "--init", "--", name], cwd=ROOT
        ):
            return 1
    return 0


def use(key):
    import json

    sys.path.insert(0, str(ROOT / "tools/src/py"))
    from harness_sdk import Client, Failure

    client = Client(ROOT)
    try:
        installed = {i["id"]: i for i in client.call("addons", "list")["addons"]}
        if key not in installed:
            record = client.call("addons", "inspect", id=key)
            client.call("addons", "import", id=key, digest=record["digest"])
        plan = client.call("addons", "plan", id=key)
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        print(
            "Executable packages run as your user. Inspect the listed sources. Enable this exact plan? 输入包名信任并启用此计划，回车取消。"
        )
        if input("> ").strip() != key:
            print("No activation / 未启用")
            return 1
        enabled = client.call("addons", "enable", id=key, approval=plan["approval"])
        print(json.dumps(enabled, ensure_ascii=False, indent=2))
        return 0
    except (EOFError, KeyboardInterrupt):
        return 1
    except Failure as exc:
        print(json.dumps(exc.response, ensure_ascii=False), file=sys.stderr)
        return 1


def main():
    if len(sys.argv) > 1:
        if sys.argv[1] == "use" and len(sys.argv) == 3:
            return use(sys.argv[2])
        if sys.argv[1] == "fetch":
            return fetch(sys.argv[2] if len(sys.argv) > 2 else "offline")
        if sys.argv[1] == "setup":
            return run("setup.py", *sys.argv[2:])
        return run("dcs_harness.py", *sys.argv[1:])
    print("DCS-Harness 2.1  |  Local workspace", ROOT)
    options = {
        "1": ["setup", "--profile", "offline"],
        "2": ["setup", "--profile", "author"],
        "3": ["doctor", "paths"],
        "4": ["resident", "info"],
        "5": ["ui", "start"],
        "6": ["--backend", "server", "control", "takeover"],
        "7": ["find", "mission"],
        "8": ["addons", "source"],
    }
    while True:
        print(
            "1 Offline / 离线准备   2 Author / 任务创作准备   3 Paths / 查找本机路径\n4 Resident / 启动或查看服务   5 Panel / 打开面板入口   6 Take over / 接管\n7 Discover / 查找任务工具   8 Addons / 扩展来源   Enter / 退出"
        )
        try:
            choice = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            return 0
        if not choice:
            return 0
        if choice in options:
            args = options[choice]
            if args[0] == "setup":
                run("setup.py", *args[1:])
            else:
                run("dcs_harness.py", *args)


if __name__ == "__main__":
    sys.exit(main())
